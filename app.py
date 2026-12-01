import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATABASE_PATH = Path(os.environ.get("YIJIN_DB_PATH", ROOT / "data" / "yijin_live.sqlite3"))
SESSION_COOKIE = "yijin_session"
SESSION_LIFETIME = timedelta(days=30)
MAX_BODY_SIZE = 64 * 1024
PASSWORD_SCRYPT_N = 2**14
_database_initialized = False


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shops (
    id INTEGER PRIMARY KEY,
    owner_user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    price_fen INTEGER NOT NULL CHECK (price_fen > 0),
    stock INTEGER NOT NULL CHECK (stock >= 0),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lives (
    id INTEGER PRIMARY KEY,
    shop_id INTEGER NOT NULL REFERENCES shops(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('scheduled', 'live', 'ended')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    buyer_id INTEGER NOT NULL REFERENCES users(id),
    shop_id INTEGER NOT NULL REFERENCES shops(id),
    total_fen INTEGER NOT NULL CHECK (total_fen > 0),
    status TEXT NOT NULL CHECK (status IN ('pending_payment', 'cancelled')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    title_snapshot TEXT NOT NULL,
    price_fen INTEGER NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0)
);
CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id);
CREATE INDEX IF NOT EXISTS idx_lives_status ON lives(status);
CREATE INDEX IF NOT EXISTS idx_orders_buyer ON orders(buyer_id);
CREATE INDEX IF NOT EXISTS idx_orders_shop ON orders(shop_id);
"""


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


def initialize_database():
    global _database_initialized
    if _database_initialized:
        return
    connection = get_connection()
    try:
        connection.executescript(SCHEMA)
    finally:
        connection.close()
    _database_initialized = True


def json_response(start_response, status, payload, headers=None):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    response_headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
    ]
    response_headers.extend(headers or [])
    start_response(f"{status} {HTTPStatus(status).phrase}", response_headers)
    return [body]


def read_json_body(environ):
    content_type = environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ApiError(415, "请求必须使用 application/json")
    try:
        length = int(environ.get("CONTENT_LENGTH") or "0")
    except ValueError:
        raise ApiError(400, "请求长度无效")
    if length <= 0 or length > MAX_BODY_SIZE:
        raise ApiError(413 if length > MAX_BODY_SIZE else 400, "请求内容为空或超出大小限制")
    raw_body = environ["wsgi.input"].read(length)
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "请求内容不是有效的 JSON")
    if not isinstance(data, dict):
        raise ApiError(400, "请求内容必须是 JSON 对象")
    return data


def required_text(data, field, label, maximum):
    value = data.get(field)
    if not isinstance(value, str):
        raise ApiError(400, f"{label}不能为空")
    value = value.strip()
    if not value or len(value) > maximum:
        raise ApiError(400, f"{label}长度须为 1 到 {maximum} 个字符")
    return value


def positive_integer(value, label, maximum=2_147_483_647):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > maximum:
        raise ApiError(400, f"{label}必须是有效的正整数")
    return value


def password_digest(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=PASSWORD_SCRYPT_N,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${PASSWORD_SCRYPT_N}$8$1${salt.hex()}${digest.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, n, r, p, salt_hex, digest_hex = encoded.split("$")
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(bytes.fromhex(digest_hex)),
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def cookie_header(token, environ, clear=False):
    parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Strict"]
    if clear:
        parts.append("Max-Age=0")
    else:
        parts.append(f"Max-Age={int(SESSION_LIFETIME.total_seconds())}")
    if os.environ.get("YIJIN_COOKIE_SECURE") == "1":
        parts.append("Secure")
    return ("Set-Cookie", "; ".join(parts))


def parse_cookie(environ, name):
    for item in environ.get("HTTP_COOKIE", "").split(";"):
        key, separator, value = item.strip().partition("=")
        if separator and key == name:
            return value
    return None


def current_user(environ, connection):
    token = parse_cookie(environ, SESSION_COOKIE)
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
    row = connection.execute(
        """SELECT users.id, users.username, users.display_name
           FROM sessions JOIN users ON users.id = sessions.user_id
           WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
        (token_hash, now_utc()),
    ).fetchone()
    return dict(row) if row else None


def require_user(environ, connection):
    user = current_user(environ, connection)
    if user is None:
        raise ApiError(401, "请先登录")
    return user


def create_session(connection, user_id):
    token = secrets.token_urlsafe(32)
    created_at = now_utc()
    expires_at = (datetime.now(timezone.utc) + SESSION_LIFETIME).isoformat(timespec="seconds")
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (hashlib.sha256(token.encode("ascii")).hexdigest(), user_id, expires_at, created_at),
    )
    return token


def ensure_same_origin(environ):
    origin = environ.get("HTTP_ORIGIN")
    if not origin:
        return
    expected = os.environ.get("YIJIN_PUBLIC_ORIGIN")
    if not expected:
        host = environ.get("HTTP_HOST", "")
        scheme = environ.get("wsgi.url_scheme", "http")
        expected = f"{scheme}://{host}"
    if origin.rstrip("/") != expected.rstrip("/"):
        raise ApiError(403, "跨站请求已拒绝")


def json_safe(row):
    return dict(row) if row is not None else None


def list_shops(connection):
    rows = connection.execute(
        """SELECT shops.id, shops.owner_user_id, shops.name, shops.description, shops.created_at,
                  users.display_name AS owner_name,
                  (SELECT COUNT(*) FROM products WHERE products.shop_id = shops.id) AS product_count
           FROM shops JOIN users ON users.id = shops.owner_user_id
           ORDER BY shops.id DESC"""
    ).fetchall()
    return [dict(row) for row in rows]


def list_products(connection, query):
    shop_id = query.get("shop_id", [None])[0]
    sql = """SELECT products.id, products.shop_id, products.title, products.description,
                    products.price_fen, products.stock, products.created_at, shops.name AS shop_name
             FROM products JOIN shops ON shops.id = products.shop_id"""
    if shop_id is not None:
        try:
            shop_id = int(shop_id)
        except ValueError:
            raise ApiError(400, "店铺编号无效")
        rows = connection.execute(sql + " WHERE products.shop_id = ? ORDER BY products.id DESC", (shop_id,))
    else:
        rows = connection.execute(sql + " ORDER BY products.id DESC")
    return [dict(row) for row in rows.fetchall()]


def list_lives(connection):
    rows = connection.execute(
        """SELECT lives.id, lives.shop_id, lives.title, lives.status, lives.created_at,
                  lives.started_at, lives.ended_at, shops.name AS shop_name, shops.owner_user_id
           FROM lives JOIN shops ON shops.id = lives.shop_id
           ORDER BY CASE lives.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,
                    lives.id DESC"""
    ).fetchall()
    return [dict(row) for row in rows]


def list_orders(connection, user):
    rows = connection.execute(
        """SELECT orders.id, orders.buyer_id, orders.shop_id, orders.total_fen,
                  orders.status, orders.created_at, shops.name AS shop_name,
                  order_items.product_id, order_items.title_snapshot AS product_title,
                  order_items.price_fen, order_items.quantity,
                  CASE WHEN orders.buyer_id = ? THEN 'buyer' ELSE 'seller' END AS viewer_role
           FROM orders
           JOIN shops ON shops.id = orders.shop_id
           JOIN order_items ON order_items.order_id = orders.id
           WHERE orders.buyer_id = ?
              OR shops.owner_user_id = ?
           ORDER BY orders.id DESC""",
        (user["id"], user["id"], user["id"]),
    ).fetchall()
    return [dict(row) for row in rows]


def own_shop(connection, user_id):
    return connection.execute("SELECT id, name FROM shops WHERE owner_user_id = ?", (user_id,)).fetchone()


def dispatch_api(environ, start_response, connection):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/")
    query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    if method not in ("GET", "HEAD", "OPTIONS"):
        ensure_same_origin(environ)

    if path == "/api/healthz" and method == "GET":
        return json_response(start_response, 200, {"status": "ok"})
    if path == "/api/auth/register" and method == "POST":
        data = read_json_body(environ)
        username = required_text(data, "username", "用户名", 30)
        if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", username):
            raise ApiError(400, "用户名须为 3 到 30 位字母、数字或下划线")
        password = data.get("password")
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            raise ApiError(400, "密码长度须为 8 到 128 位")
        display_name = data.get("display_name", username)
        if not isinstance(display_name, str) or not display_name.strip() or len(display_name.strip()) > 48:
            raise ApiError(400, "昵称长度须为 1 到 48 个字符")
        try:
            with connection:
                cursor = connection.execute(
                    "INSERT INTO users (username, display_name, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (username, display_name.strip(), password_digest(password), now_utc()),
                )
                user_id = cursor.lastrowid
                token = create_session(connection, user_id)
        except sqlite3.IntegrityError:
            raise ApiError(409, "用户名已被使用")
        user = {"id": user_id, "username": username, "display_name": display_name.strip()}
        return json_response(start_response, 201, {"user": user}, [cookie_header(token, environ)])
    if path == "/api/auth/login" and method == "POST":
        data = read_json_body(environ)
        username = required_text(data, "username", "用户名", 30)
        password = data.get("password")
        if not isinstance(password, str) or len(password) > 128:
            raise ApiError(400, "密码格式无效")
        row = connection.execute(
            "SELECT id, username, display_name, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if row is None or not verify_password(password, row["password_hash"]):
            raise ApiError(401, "用户名或密码错误")
        with connection:
            token = create_session(connection, row["id"])
        user = {"id": row["id"], "username": row["username"], "display_name": row["display_name"]}
        return json_response(start_response, 200, {"user": user}, [cookie_header(token, environ)])
    if path == "/api/auth/logout" and method == "POST":
        token = parse_cookie(environ, SESSION_COOKIE)
        if token:
            token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
            with connection:
                connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return json_response(start_response, 200, {"ok": True}, [cookie_header("", environ, clear=True)])
    if path == "/api/me" and method == "GET":
        return json_response(start_response, 200, {"user": current_user(environ, connection)})
    if path == "/api/shops" and method == "GET":
        return json_response(start_response, 200, {"shops": list_shops(connection)})
    if path == "/api/shops" and method == "POST":
        user = require_user(environ, connection)
        data = read_json_body(environ)
        name = required_text(data, "name", "店铺名称", 60)
        description = data.get("description", "")
        if not isinstance(description, str) or len(description.strip()) > 500:
            raise ApiError(400, "店铺介绍最多 500 个字符")
        try:
            with connection:
                cursor = connection.execute(
                    "INSERT INTO shops (owner_user_id, name, description, created_at) VALUES (?, ?, ?, ?)",
                    (user["id"], name, description.strip(), now_utc()),
                )
        except sqlite3.IntegrityError:
            raise ApiError(409, "每个账号目前只能开设一家店铺")
        return json_response(start_response, 201, {"shop": {"id": cursor.lastrowid, "name": name}})
    if path == "/api/products" and method == "GET":
        return json_response(start_response, 200, {"products": list_products(connection, query)})
    if path == "/api/products" and method == "POST":
        user = require_user(environ, connection)
        shop = own_shop(connection, user["id"])
        if shop is None:
            raise ApiError(403, "请先开设店铺")
        data = read_json_body(environ)
        title = required_text(data, "title", "商品名称", 100)
        description = data.get("description", "")
        if not isinstance(description, str) or len(description.strip()) > 1000:
            raise ApiError(400, "商品介绍最多 1000 个字符")
        price_fen = positive_integer(data.get("price_fen"), "商品价格")
        stock = data.get("stock")
        if isinstance(stock, bool) or not isinstance(stock, int) or stock < 0 or stock > 1_000_000:
            raise ApiError(400, "库存须为 0 到 1000000 的整数")
        with connection:
            cursor = connection.execute(
                """INSERT INTO products
                   (shop_id, title, description, price_fen, stock, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (shop["id"], title, description.strip(), price_fen, stock, now_utc()),
            )
        return json_response(start_response, 201, {"product_id": cursor.lastrowid})
    if path == "/api/lives" and method == "GET":
        return json_response(start_response, 200, {"lives": list_lives(connection)})
    if path == "/api/lives" and method == "POST":
        user = require_user(environ, connection)
        shop = own_shop(connection, user["id"])
        if shop is None:
            raise ApiError(403, "请先开设店铺")
        data = read_json_body(environ)
        title = required_text(data, "title", "直播标题", 100)
        with connection:
            cursor = connection.execute(
                "INSERT INTO lives (shop_id, title, status, created_at) VALUES (?, ?, 'scheduled', ?)",
                (shop["id"], title, now_utc()),
            )
        return json_response(start_response, 201, {"live_id": cursor.lastrowid, "status": "scheduled"})
    live_action = re.fullmatch(r"/api/lives/([0-9]+)/(start|end)", path)
    if live_action and method == "POST":
        user = require_user(environ, connection)
        live_id = int(live_action.group(1))
        action = live_action.group(2)
        current_status = "scheduled" if action == "start" else "live"
        next_status = "live" if action == "start" else "ended"
        timestamp_column = "started_at" if action == "start" else "ended_at"
        with connection:
            cursor = connection.execute(
                f"""UPDATE lives SET status = ?, {timestamp_column} = ?
                    WHERE id = ? AND status = ? AND shop_id IN
                    (SELECT id FROM shops WHERE owner_user_id = ?)""",
                (next_status, now_utc(), live_id, current_status, user["id"]),
            )
        if cursor.rowcount == 0:
            raise ApiError(404, "直播不存在、状态不匹配或无权操作")
        return json_response(start_response, 200, {"live_id": live_id, "status": next_status})
    if path == "/api/orders" and method == "GET":
        user = require_user(environ, connection)
        return json_response(start_response, 200, {"orders": list_orders(connection, user)})
    if path == "/api/orders" and method == "POST":
        user = require_user(environ, connection)
        data = read_json_body(environ)
        product_id = positive_integer(data.get("product_id"), "商品编号")
        quantity = positive_integer(data.get("quantity", 1), "购买数量", 99)
        try:
            connection.execute("BEGIN IMMEDIATE")
            product = connection.execute(
                """SELECT products.id, products.shop_id, products.title, products.price_fen,
                          products.stock, shops.owner_user_id
                   FROM products JOIN shops ON shops.id = products.shop_id
                   WHERE products.id = ?""",
                (product_id,),
            ).fetchone()
            if product is None:
                raise ApiError(404, "商品不存在")
            if product["owner_user_id"] == user["id"]:
                raise ApiError(400, "不能购买自己店铺的商品")
            if product["stock"] < quantity:
                raise ApiError(409, "商品库存不足")
            total_fen = product["price_fen"] * quantity
            timestamp = now_utc()
            connection.execute("UPDATE products SET stock = stock - ? WHERE id = ?", (quantity, product_id))
            order_cursor = connection.execute(
                """INSERT INTO orders (buyer_id, shop_id, total_fen, status, created_at)
                   VALUES (?, ?, ?, 'pending_payment', ?)""",
                (user["id"], product["shop_id"], total_fen, timestamp),
            )
            order_id = order_cursor.lastrowid
            connection.execute(
                """INSERT INTO order_items (order_id, product_id, title_snapshot, price_fen, quantity)
                   VALUES (?, ?, ?, ?, ?)""",
                (order_id, product_id, product["title"], product["price_fen"], quantity),
            )
            connection.commit()
        except ApiError:
            connection.rollback()
            raise
        except sqlite3.Error:
            connection.rollback()
            raise
        return json_response(start_response, 201, {"order_id": order_id, "status": "pending_payment"})
    order_action = re.fullmatch(r"/api/orders/([0-9]+)/cancel", path)
    if order_action and method == "POST":
        user = require_user(environ, connection)
        order_id = int(order_action.group(1))
        try:
            connection.execute("BEGIN IMMEDIATE")
            order = connection.execute(
                """SELECT orders.id, orders.status, order_items.product_id, order_items.quantity
                   FROM orders JOIN order_items ON order_items.order_id = orders.id
                   WHERE orders.id = ? AND orders.buyer_id = ?""",
                (order_id, user["id"]),
            ).fetchone()
            if order is None:
                raise ApiError(404, "订单不存在或无权取消")
            if order["status"] != "pending_payment":
                raise ApiError(409, "当前订单状态不可取消")
            connection.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
            connection.execute(
                "UPDATE products SET stock = stock + ? WHERE id = ?",
                (order["quantity"], order["product_id"]),
            )
            connection.commit()
        except ApiError:
            connection.rollback()
            raise
        except sqlite3.Error:
            connection.rollback()
            raise
        return json_response(start_response, 200, {"order_id": order_id, "status": "cancelled"})
    if path.startswith("/api/"):
        raise ApiError(404, "API 接口不存在")
    raise ApiError(404, "页面不存在")


def application(environ, start_response):
    try:
        initialize_database()
        path = environ.get("PATH_INFO", "/")
        if path == "/":
            target = STATIC_DIR / "index.html"
        elif path.startswith("/static/"):
            target = (STATIC_DIR / path.removeprefix("/static/")).resolve()
            if STATIC_DIR.resolve() not in target.parents:
                raise ApiError(404, "文件不存在")
        elif path == "/favicon.ico":
            target = STATIC_DIR / "favicon.svg"
        else:
            target = None
        if target is not None:
            if not target.is_file():
                raise ApiError(404, "文件不存在")
            body = target.read_bytes()
            content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            headers = [
                ("Content-Type", f"{content_type}; charset=utf-8" if content_type.startswith("text/") or content_type == "application/javascript" else content_type),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-cache"),
                ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "strict-origin-when-cross-origin"),
                ("Content-Security-Policy", "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; img-src 'self' data:; connect-src 'self';"),
            ]
            start_response("200 OK", headers)
            return [body]
        connection = get_connection()
        try:
            return dispatch_api(environ, start_response, connection)
        finally:
            connection.close()
    except ApiError as error:
        return json_response(start_response, error.status, {"error": error.message})


def main():
    from wsgiref.simple_server import make_server

    host = os.environ.get("YIJIN_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"yijin_live development server listening on http://{host}:{port}", file=sys.stderr)
    make_server(host, port, application).serve_forever()


if __name__ == "__main__":
    main()
