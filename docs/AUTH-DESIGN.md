# Auth 模块设计

Auth 为创作者提供邮箱注册、密码登录、Google 登录、会话恢复和退出。两种登录方式最终都取得本站会话，业务接口统一使用本站用户 ID。当前 Vue 的 `/create` 页面展示登录账号，后端以 `GET /api/auth/me` 验证身份。后续 Create 写入接口可复用同一鉴权依赖，并按业务资源校验归属。Home 和已发布作品的 Play 按产品设计开放给访客。[PRD · Auth](PRD.md#31-auth)

## 1. 系统边界和数据模型

Vue 通过同源的 Nginx 代理调用 FastAPI。MySQL 持久化账号和外部身份。Redis 管理会话及短期 OAuth 状态。Google 在登录时验证外部身份，本站的会话校验、刷新和退出由 FastAPI 与 Redis 完成。[Compose 配置](../compose.yaml) · [同源代理](../frontend/nginx.conf)

![账号数据关系图。一个本站用户可以关联零个或多个外部身份，每个提供方最多关联一个。一个用户可以拥有多条独立 Redis 会话。](images/auth-data-model.png)

| MySQL 表 | 字段及约束 | 用途 |
| --- | --- | --- |
| `users` | `id CHAR(36)` 为 UUID 主键。规范化后的 `email VARCHAR(254)` 唯一且必填。`password_hash VARCHAR(255)` 可空。 | 管理本站账号。密码注册保存 Argon2id 哈希，Google 首次创建的账号密码字段为 `NULL`。 |
| `external_identities` | `provider VARCHAR(32)` 与 `subject VARCHAR(255)` 为联合主键。`user_id CHAR(36)` 外键指向 `users.id`，级联删除。另有 `UNIQUE(provider, user_id)`。 | 将外部身份绑定到本站账号。Google 使用 `provider='google'` 和 ID Token 中的 `sub`。同一账号在每个提供方最多绑定一个身份。 |

FastAPI 启动时初始化两张表。已有数据库若仍要求 `password_hash NOT NULL`，启动时将该列改为可空，已有密码哈希继续用于登录。[账号表](../backend/app/repositories/sql/users.sql) · [外部身份表](../backend/app/repositories/sql/external_identities.sql) · [初始化逻辑](../backend/app/repositories/database_init.py)

| Redis 键 | 存储内容 | 有效期 |
| --- | --- | --- |
| `auth:session:<sid>` | Hash，包含 `user_id` 和 `refresh_token_hash`。后者是刷新密钥的 SHA-256 哈希。 | 从登录起 7 天，刷新保留剩余 TTL。 |
| `auth:google:<SHA-256(state)>` | JSON 数组 `[nonce, code_verifier]`，对应一次 Google 授权请求。 | 10 分钟，合法回调使用 `GETDEL` 原子读取并删除。 |

## 2. 邮箱注册、登录和会话

1. **注册**。后端校验邮箱格式和密码长度（8–128 字符），对规范化的邮箱做大小写折叠，并用数据库唯一约束处理重复注册。注册返回账号 ID 和邮箱，用户随后用密码登录。当前邮箱注册按邮箱字符串建立账号，邮箱所有权验证属于后续功能。
2. **登录**。后端按邮箱查询账号并验证 Argon2id 哈希。错误密码、不存在的账号和仅有 Google 身份的账号返回相同的登录失败信息。验证成功后，服务端创建一条 Redis 会话，将 Access Token 放在 JSON 响应里，并设置 Refresh Cookie。
3. **鉴权与恢复**。Access Token 是有效期 15 分钟的 HS256 JWT，包含 `sub`（本站用户 ID）、`sid`（会话 ID）、`iat`、`iss` 和 `exp`。Vue 仅在内存保存 JWT，通过 `Authorization: Bearer <jwt>` 传递。后端验证 JWT 后检查 Redis 会话中的用户 ID 是否匹配。页面重新加载时，内存中的 JWT 消失，Vue 用 Refresh Cookie 换取 JWT，再调用 `/me`。已有 JWT 调用 `/me` 返回 `401` 时，Vue 也会尝试刷新一次。
4. **刷新**。Refresh Cookie 的值为 `<sid>.<随机密钥>`。Redis Lua 脚本在一次原子操作中检查有效期和当前哈希、替换为新哈希，并返回剩余 TTL。两个请求同时使用同一个旧凭证时只有一个成功。浏览器支持 Web Locks 时，前端会跨标签页串行执行登录、会话恢复和退出。
5. **退出**。后端用有效 Bearer JWT 或当前 Refresh Cookie 定位并撤销对应会话，再清除 Cookie。与该会话关联的 JWT 即使尚未过期，随后访问受保护接口也会得到 `401`。同一账号的独立会话各自生效。

Refresh Cookie 使用 `HttpOnly`、`SameSite=Strict` 和 `Path=/api/auth`。当 `AUTH_ORIGIN` 配置为 HTTPS 时加上 `Secure`。注册、登录、刷新和退出检查请求来源。每次鉴权查询 Redis 的成本换来即时撤销。Redis 或 MySQL 的连接异常由 Auth API 返回 `503`。[后端实现](../backend/app/main.py) · [前端会话实现](../frontend/src/auth.js)

## 3. Google OAuth 和 OpenID Connect

Google 使用 OAuth 2.0 授权码流程及 OpenID Connect（OIDC）。授权码供 FastAPI 向 Google 换取 ID Token，ID Token 提供经过验证的 Google 身份。本站使用自己的 JWT 承载 API 访问身份。请求权限范围为 `openid email`。[Google 登录实现](../backend/app/google.py) · [Google OIDC 指南](https://developers.google.com/identity/openid-connect/openid-connect)

![Google 登录时序图。从浏览器请求开始，经过 Google 授权、FastAPI 校验和 MySQL 映射。FastAPI 建立 Redis 会话后，浏览器可通过刷新接口取得本站 JWT。](images/auth-google-flow.png)

1. **发起**。登录或注册页查询 `GET /api/auth/providers`。配置 Google 客户端后，按钮链接到 `GET /api/auth/google/start`。FastAPI 生成 `state`、`nonce` 和 PKCE `code_verifier`，记录短期状态，并用 `google_login_state` Cookie 将 `state` 绑定到发起授权的浏览器。该 Cookie 使用 `HttpOnly`、`SameSite=Lax` 和回调专用路径，以便 Google 跨站顶层跳转时携带。授权请求使用 `S256` 生成 PKCE challenge。
2. **回调与换码**。Google 将授权码与 `state` 带回 `GET /api/auth/google/callback`。FastAPI 比对 Cookie 与回调的 `state`，消费对应 Redis 记录，再用授权码、客户端凭据、回调地址及 `code_verifier` 请求 Google Token Endpoint。取消授权、过期或重复回调会返回登录页和对应提示。
3. **验证 Google 身份**。FastAPI 通过 Google JWKS 查找签名公钥，校验 ID Token 的 RS256 签名、签发者、受众、`iat`、`exp` 和 `nonce`，校验可选的 `azp`，并要求 `email_verified=true`。验证后的 `sub` 用于查外部身份，规范化邮箱用于创建本站账号。
4. **映射账号**。后端先查 `('google', sub)`。已有映射直接返回其 `user_id`，Google 邮箱变化时沿用原账号和原本站邮箱。首次登录且邮箱可用时，在同一 MySQL 事务中创建账号和身份映射。唯一键冲突时回滚并重查该身份，以处理并发首登。若邮箱已属于另一个本站账号，则返回 `email_in_use`，提示使用原方式登录。
5. **建立本站会话**。回调创建 Redis 会话并设置本站 Refresh Cookie，清除 OAuth 状态 Cookie 后重定向到 `/create`。Vue 通过 `/refresh` 获取本站 JWT 并调用 `/me`。Google 的令牌只在后端处理授权结果时使用，本站持久化的是外部身份映射。

## 4. 接口与用户反馈

| 接口 | 成功结果 | 主要失败反馈 |
| --- | --- | --- |
| `POST /api/auth/register` | `201`，返回 `{id, email}` | 邮箱已注册 `409`，输入校验失败 `422` |
| `POST /api/auth/login` | `200`，返回 `{access_token, token_type}` 并设置 Refresh Cookie | 邮箱或密码错误 `401`，输入校验失败 `422` |
| `GET /api/auth/me` | `200`，返回当前 `{id, email}` | JWT 或会话无效 `401` |
| `POST /api/auth/refresh` | `200`，返回 JWT 并轮换 Refresh Cookie | 缺少凭证、已轮换、到期或会话撤销 `401` |
| `POST /api/auth/logout` | `204`，清除 Cookie，可重复调用 | 来源不符 `403`，存储连接异常 `503` |
| `GET /api/auth/providers` | `200`，返回 `{google: true/false}` | Vue 根据返回值控制 Google 入口 |
| `GET /api/auth/google/start` | `303`，重定向至 Google | 未配置时跳回 `/login?oauth=unavailable` |
| `GET /api/auth/google/callback` | `303`，重定向至 `/create` | 跳回 `/login?oauth=<原因>`，页面将 `expired`、`cancelled`、`failed`、`email_in_use` 转为中文提示 |

## 5. 扩展设计

### 已有账号主动绑定

当前 Google 首次登录会为新账号建立身份映射。已有账号的主动绑定可从登录后的账号设置发起，由本站先验证当前会话并要求用户重新确认身份。服务端在短期授权状态中记录 `bind` 操作、发起会话和目标 `user_id`。OAuth 回调重新验证发起会话，并将已验证的外部身份写入该用户的映射。写入前检查该外部身份是否已归属其他账号，以及同一用户是否已有该提供方的映射。解绑时检查账号仍保有至少一种登录方式。邮箱冲突提示继续引导用户先登录原账号，再主动绑定。

### 新增提供方，以 GitHub 为例

| 层次 | 扩展方式 |
| --- | --- |
| 提供方接入 | 新增 `github` 配置及独立回调地址。将当前 Google 专用逻辑抽为提供方适配器，分别生成授权地址、交换授权码，并输出经过验证的 `provider`、`subject` 和邮箱。 |
| 身份获取 | GitHub OAuth App 通过授权码换取 Access Token，调用 `GET /user` 得到稳定的数字 `id`，以字符串作为 `subject`。创建新账号需要邮箱时，申请 `user:email` 并调用 `GET /user/emails` 获取已验证邮箱。取不到已验证邮箱时提示用户补充并验证邮箱后再完成注册。 |
| 账号映射 | 复用 `external_identities` 的联合主键、事务和冲突规则。单独存放不同提供方的临时状态，同一本站用户可以分别关联一个 Google 身份和一个 GitHub 身份。 |
| 前端和会话 | 根据后端启用的提供方渲染按钮。登录和绑定分别处理回调结果。登录成功后复用当前 Redis 会话、Refresh Cookie、JWT 和退出入口。 |

本节描述 GitHub 和主动绑定的后续设计。当前提供方为 Google，绑定记录来自 Google 首次登录注册流程。[GitHub OAuth App 授权流程](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps) · [GitHub 邮箱接口](https://docs.github.com/en/rest/users/emails#list-email-addresses-for-the-authenticated-user)

## 6. 配置和验收

- **本地启动**。按 README 配置 `.env` 后运行 `docker compose up --build`。Google Auth Platform 使用 Web application 客户端。本地回调地址是 `http://localhost:8080/api/auth/google/callback`，需与 `AUTH_ORIGIN` 加回调路径完全一致。后端读取 `GOOGLE_CLIENT_ID` 和 `GOOGLE_CLIENT_SECRET`，两项齐备后才展示 Google 按钮。[启动说明](../README.md) · [环境变量示例](../.env.example)
- **自动验收**。Compose 运行时执行 `python backend/tests/auth_smoke.py`。覆盖输入校验、重复邮箱、错误密码、登录、刷新并发和重放、退出撤销及独立会话。Google 接入时另用模拟 Google 响应和真实 MySQL、Redis 验证首次登录、重复登录、邮箱冲突、无效 `nonce`、回调重放及会话刷新退出。[测试入口](../backend/tests/auth_smoke.py)
- **浏览器验收**。用户已完成真实 Google 登录，验收截图显示授权后返回本地 `/create` 并展示当前账号。复验时可使用一个未在本站注册的 Google 账号完成首次登录，刷新页面检查会话，退出后直接访问 `/create` 检查跳回登录页，再次用同一 Google 账号登录检查账号复用。
