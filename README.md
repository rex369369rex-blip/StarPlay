# 星游工坊

## 本地启动

1. 复制 `.env.example` 为 `.env`，填写 `MYSQL_PASSWORD` 和至少 32 字节的随机 `AUTH_JWT_SECRET`。`AUTH_ORIGIN` 默认对应本地浏览器地址 `http://localhost:8080`，服务会自动同时接受同协议的 `localhost` 与 `127.0.0.1` 地址；需要其他来源时可在 `AUTH_ORIGINS` 中填写逗号分隔的允许列表。
2. 在仓库根目录运行 `docker compose up --build`。Compose 启动 MySQL、Redis、RabbitMQ、FastAPI、Vue 和游戏互动 Worker。打开 [发现页](http://localhost:8080) 或 [账号页面](http://localhost:8080/login)。
3. 切到「注册」，填写邮箱和至少 8 字符的密码。注册成功后登录，进入 `/create`。从导航打开「我的账号」查看邮箱，刷新页面确认会话恢复。退出后重新访问 `/create` 应回到登录页。

浏览器通过同源代理访问 FastAPI。HTTPS 入口需要将 `AUTH_ORIGIN` 设为对应的 `https://` 源，服务会为刷新 Cookie 加上 `Secure`。

## 后端本地 Python 环境

安装 uv 后，在项目根目录运行 `uv sync --project backend --locked`，即可用 Python 3.12 创建 `backend/.venv` 并安装锁定的依赖。运行 `uv run --project backend python --version` 检查解释器。启动完整服务仍使用 Docker Compose。

## Home 与作品详情

首次启动时，FastAPI 在 MySQL 写入《图书馆夜巡》和《星港快递》的作品元数据。封面由前端静态服务提供。访客可浏览、搜索和按标签筛选作品，打开详情后可查看封面、简介、发布时间和评论。详情页显示「暂未开放游玩」。

1. 未登录时打开首页，确认两张作品卡片显示封面、标题、简介、标签、发布时间和点赞数。输入「星港」或筛选「互动剧情」，确认列表按条件变化。
2. 点击任意作品，确认进入对应的 `/games/<slug>`，刷新后仍可打开。
3. 从详情页登录，点赞、取消点赞并发表评论。等页面更新后刷新，确认点赞状态、数量和评论仍与数据库一致。评论显示玩家代号。
4. 在测试环境执行 `docker compose stop game-worker`，再提交一次互动。写接口应返回 HTTP 202，状态为 `pending`。执行 `docker compose start game-worker` 后，状态应变为 `applied`，刷新详情页可见结果。

| 接口 | 用途 |
| --- | --- |
| `GET /api/games` | 获取已发布作品列表 |
| `GET /api/games/{slug}` | 获取作品详情 |
| `GET /api/games/{slug}/comments` | 获取评论，使用响应里的 `next_before` 作为下一页的 `before` 参数 |
| `PUT /api/games/{slug}/like` | 提交 `{id, liked}`，设置本人点赞状态 |
| `POST /api/games/{slug}/comments` | 提交 `{id, content}`，发表评论 |
| `GET /api/game-interactions/{id}` | 使用同一账号查询互动处理结果 |

互动写接口要求 Bearer JWT，`id` 由客户端生成，重试沿用同一个 UUID。API 收到 RabbitMQ 的发布确认后返回 202。Worker 在同一 MySQL 事务内保存互动结果和操作记录，提交成功后确认消息。重复消息不会重复入库。已有 RabbitMQ 数据卷保留最初创建的账号凭据。

## 接口与会话

| 接口 | 行为 |
| --- | --- |
| `POST /api/auth/register` | 接收邮箱和密码，创建账户并返回用户资料 |
| `POST /api/auth/login` | 验证邮箱和密码，返回 JWT，并设置刷新 Cookie |
| `GET /api/auth/me` | 使用 Bearer JWT 获取当前用户资料 |
| `POST /api/auth/refresh` | 使用刷新 Cookie 换取新 JWT，同时轮换 Cookie |
| `POST /api/auth/logout` | 撤销当前会话并清除 Cookie |

JWT 有效期为 15 分钟，页面仅在内存保存 JWT。Redis 以 `auth:session:<sid>` 为键保存 `user_id` 和 `refresh_token_hash`，会话自登录起 7 天到期，刷新保留剩余 TTL。FastAPI 启动时初始化 MySQL 用户表，密码使用 Argon2id 哈希。

服务运行后可执行 `python backend/tests/auth_smoke.py`，验证注册、重复邮箱、登录、并发刷新和会话撤销。API 文档见 [OpenAPI](http://localhost:8080/api/docs)。

## 启用 Google 登录

1. 在 Google Cloud 选择项目，在 Google Auth Platform 填写 Branding 中的应用名和联系邮箱。个人 Gmail 测试选择 External。在 Audience 的 Testing 页面可将测试邮箱加入 Test users。
2. 在 Clients 新建 **Web application** 客户端，将 `http://localhost:8080/api/auth/google/callback` 加入 **Authorized redirect URIs**。回调地址必须与 `AUTH_ORIGIN` 加 `/api/auth/google/callback` 完全一致。[Google OpenID Connect 指南](https://developers.google.com/identity/openid-connect/openid-connect)
3. 将客户端的 ID 和密钥填入本地 `.env` 中的 `GOOGLE_CLIENT_ID` 和 `GOOGLE_CLIENT_SECRET`，然后执行 `docker compose up --build -d`。两项均已配置时，登录注册页会显示「使用 Google 继续」。
4. 使用一个尚未在本站注册的邮箱完成首次 Google 登录。退出后用同一 Google 账号再登录，确认进入同一账号。若该邮箱已有密码账号，页面会提示使用原方式登录。

FastAPI 用一次性 `state` 确认回调来自本次登录，用 PKCE 保护授权码，再验证 Google ID Token 的签名、签发者、受众、有效期、`nonce` 和邮箱验证状态。MySQL 的 `external_identities` 用 `(provider, subject)` 将 Google 的 `sub` 映射到本站用户。回调建立本站 Redis 会话并设置 Refresh Cookie，页面通过已有刷新接口取得本站 JWT。
