# 亿锦直播电商

亿锦直播是一个可运行的全栈业务 MVP：用户注册/登录、开设店铺、发布商品、管理直播场次，以及创建/取消订单和库存扣减。页面为中文响应式界面；后端使用 Python WSGI、SQLite 和标准库，容器部署使用 Gunicorn。

> **当前范围：** 直播间支持场次预约、开始和结束管理，不包含真实音视频推流；订单可创建和取消，不包含在线支付、退款、物流、发票、结算或税务。请勿将演示流程视为已完成支付交易。产品上线前还需补充实名/商家资质、内容审核、风控和运营后台。

## 本地运行

需要 Python 3.13 或兼容版本。无需安装 Python 依赖即可启动开发服务器：

```powershell
python app.py
```

访问 <http://127.0.0.1:8000>。开发服务默认只监听本机地址。数据库默认写入 `data/yijin_live.sqlite3`，可用 `YIJIN_DB_PATH` 修改。

运行测试：

```powershell
python -m unittest discover -s tests -v
```

## API 概览

所有 API 均返回 JSON；写请求使用 `Content-Type: application/json`，登录态通过 HttpOnly、SameSite Strict 的会话 Cookie 保持。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/api/auth/register` | 注册并登录（用户名、昵称、密码） |
| `POST` | `/api/auth/login` | 登录 |
| `POST` | `/api/auth/logout` | 退出 |
| `GET` | `/api/me` | 当前用户 |
| `GET` / `POST` | `/api/shops` | 浏览店铺 / 创建店铺（每个账号一家） |
| `GET` / `POST` | `/api/products` | 浏览商品 / 店主上架商品 |
| `GET` / `POST` | `/api/lives` | 浏览直播场次 / 创建场次 |
| `POST` | `/api/lives/{id}/start` | 开始直播场次 |
| `POST` | `/api/lives/{id}/end` | 结束直播场次 |
| `GET` / `POST` | `/api/orders` | 查看订单 / 创建待处理订单并扣库存 |
| `POST` | `/api/orders/{id}/cancel` | 取消待处理订单并恢复库存 |
| `GET` | `/api/healthz` | 容器健康检查 |

价格以整数分（`price_fen`）存储；订单创建和库存变更使用 SQLite 写事务。当前订单状态只有 `pending_payment` 和 `cancelled`，没有“支付成功”入口。

## 阿里云单机部署（MVP）

部署目标为一台阿里云 ECS（Docker + HTTPS 反向代理），适合验证业务流程，不是高可用或大规模直播方案。

1. 在 ECS 安装 Docker Compose 插件；配置安全组，仅开放 SSH 和 HTTPS。不要将应用端口 `8000` 公网开放。
2. 获取项目代码，在项目目录创建 `.env`，配置实际站点 HTTPS 源站：

   ```dotenv
   YIJIN_PUBLIC_ORIGIN=https://live.example.com
   ```

3. 运行 `docker compose up -d --build`。Compose 将 SQLite 数据保存在 `yijin-data` 持久卷中；访问 `http://127.0.0.1:8000/api/healthz` 检查健康状态。
4. 使用 Nginx、阿里云云服务器证书或负载均衡配置 HTTPS，并将域名反向代理到 ECS 本机的 `127.0.0.1:8000`。`YIJIN_PUBLIC_ORIGIN` 必须与浏览器地址的 scheme 和域名完全一致。
5. 配置定期数据库备份并验证恢复；上线前轮换密钥/密码并进行安全、容量和恢复演练。SQLite 及单实例不适合多副本横向扩展。

容器启用 `YIJIN_COOKIE_SECURE=1`，生产环境应使用 HTTPS。生产部署可另外配置阿里云 RDS（迁移数据库层）、OSS（商品/回放媒体）、视频直播/实时音视频服务（推拉流与转码）、内容安全、短信、消息队列、支付渠道、日志监控及 WAF；这些云资源与外部服务尚未创建或接通。

## 生产化前的主要工作

- 为主播/观众实现 WebRTC 或云直播推拉流、低延迟播放、弹幕互动、连麦与录制。
- 接入经审核的支付渠道，设计支付回调验签、退款、幂等、对账和商家结算。
- 补充实名与商家资质审核、商品/直播内容审核、举报与风控流程。
- 将 SQLite 单机数据层迁移至托管关系型数据库，并加入缓存、任务队列、备份和监控。
- 加强账号找回、限流、审计、隐私政策及个人信息保护流程。
