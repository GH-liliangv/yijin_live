import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

import app


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.sqlite3"
        self.environment = patch.multiple(
            app,
            DATABASE_PATH=self.database_path,
            _database_initialized=False,
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def request(self, path, method="GET", body=None, cookie=None):
        payload = b"" if body is None else json.dumps(body).encode("utf-8")
        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(payload)),
            "wsgi.input": io.BytesIO(payload),
            "HTTP_HOST": "localhost:8000",
            "wsgi.url_scheme": "http",
            "HTTP_ORIGIN": "http://localhost:8000",
        })
        if cookie:
            environ["HTTP_COOKIE"] = cookie
        status_headers = {}

        def start_response(status, headers):
            status_headers["status"] = int(status.split()[0])
            status_headers["headers"] = dict(headers)

        response = b"".join(app.application(environ, start_response))
        status_headers["body"] = json.loads(response.decode("utf-8")) if response else None
        return status_headers

    def register(self, username):
        response = self.request(
            "/api/auth/register",
            "POST",
            {"username": username, "password": "test-password-123"},
        )
        self.assertEqual(response["status"], 201)
        return response["headers"]["Set-Cookie"].split(";", 1)[0]

    def test_shop_product_order_cancel_and_live_lifecycle(self):
        seller_cookie = self.register("seller_01")
        created_shop = self.request(
            "/api/shops", "POST", {"name": "山野小铺", "description": "认真挑选的好物"}, seller_cookie
        )
        self.assertEqual(created_shop["status"], 201)

        created_product = self.request(
            "/api/products",
            "POST",
            {"title": "手作茶杯", "description": "日常好物", "price_fen": 2590, "stock": 2},
            seller_cookie,
        )
        self.assertEqual(created_product["status"], 201)

        scheduled = self.request("/api/lives", "POST", {"title": "周末好物分享"}, seller_cookie)
        self.assertEqual(scheduled["status"], 201)
        live_id = scheduled["body"]["live_id"]
        started = self.request(f"/api/lives/{live_id}/start", "POST", {}, seller_cookie)
        self.assertEqual(started["body"]["status"], "live")

        buyer_cookie = self.register("buyer_01")
        order = self.request(
            "/api/orders",
            "POST",
            {"product_id": created_product["body"]["product_id"], "quantity": 2},
            buyer_cookie,
        )
        self.assertEqual(order["status"], 201)
        self.assertEqual(
            self.request("/api/products")["body"]["products"][0]["stock"],
            0,
        )

        cancelled = self.request(
            f"/api/orders/{order['body']['order_id']}/cancel", "POST", {}, buyer_cookie
        )
        self.assertEqual(cancelled["body"]["status"], "cancelled")
        self.assertEqual(
            self.request("/api/products")["body"]["products"][0]["stock"],
            2,
        )

        ended = self.request(f"/api/lives/{live_id}/end", "POST", {}, seller_cookie)
        self.assertEqual(ended["body"]["status"], "ended")

    def test_rejects_duplicate_user_and_cross_origin_write(self):
        self.register("unique_user")
        duplicate = self.request(
            "/api/auth/register",
            "POST",
            {"username": "unique_user", "password": "test-password-123"},
        )
        self.assertEqual(duplicate["status"], 409)

        environ = {}
        setup_testing_defaults(environ)
        environ.update({
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/shops",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": "2",
            "wsgi.input": io.BytesIO(b"{}"),
            "HTTP_HOST": "localhost:8000",
            "wsgi.url_scheme": "http",
            "HTTP_ORIGIN": "https://attacker.example",
        })
        result = {}

        def start_response(status, headers):
            result["status"] = int(status.split()[0])

        response = b"".join(app.application(environ, start_response))
        self.assertEqual(result["status"], 403)
        self.assertEqual(json.loads(response)["error"], "跨站请求已拒绝")


if __name__ == "__main__":
    unittest.main()
