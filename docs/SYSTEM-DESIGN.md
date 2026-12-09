# 星游工坊系统设计

星游工坊是一个 AI 网页游戏创作与分发平台。创作者登录后，在 Create 输入创意，可附上图片或文本。系统生成并检查可运行的游戏，创作者预览后确认发布。访客通过 Home 发现作品，在 Play 页面直接游玩。创作者也可从作品集打开已有版本继续迭代。

## 1. 系统架构

```mermaid
flowchart LR
    User["浏览器"] --> Web["Nginx + Vue 3<br/>登录、Create、Home、Play"]
    Web -->|"同源 API / SSE"| API["FastAPI"]
    API --> DB[("MySQL · 业务数据")]
    API --> Redis[("Redis · 会话、缓存、热榜")]
    API --> MQ["RabbitMQ"]
    MQ --> IW["互动 Worker"]
    IW --> DB
    IW --> MQ
    MQ --> HW["热榜 Worker"]
    HW --> Redis
    API --> Agent["LangGraph · 创作工作流"]
    Agent --> Model["DeepSeek API"]
    Agent -->|"Unix Socket"| Test["隔离的 Playwright 容器"]
    Agent --> State[("SQLite · 任务检查点")]
    Agent --> Store[("MinIO · 存储游戏及创作产物")]
    API --> Store
    User -->|"预览及播放资源请求"| Assets["Nginx · 独立资源入口"]
    Assets --> Store
```

- Vue 与 FastAPI 分别承担界面和业务接口。前端 Nginx 在同一来源下提供页面并代理 API，独立 Nginx 入口负责游戏资源访问。
- MySQL 保存业务状态，Redis 提供可撤销登录会话、游戏元数据缓存和热榜。RabbitMQ 将点赞、评论和热度处理交给后台 Worker。点赞和评论投递失败时，后端可直接用 MySQL 事务处理。
- LangGraph 编排创作角色和重试路径，DeepSeek 的 `deepseek-flash` 提供模型能力，Playwright 执行真实浏览器操作。 [模型调用](../backend/app/agent/models/deepseek.py)

本地用 `docker compose up --build` 启动。站点为 `http://localhost:8080`，默认资源入口为 `http://127.0.0.1:8081`。先根据 `.env.example` 创建 `.env`，配置 MySQL 密码和 JWT 密钥。运行真实 Create 需要 `DEEPSEEK_API_KEY`，启用 Google 登录需要单独配置 OAuth 客户端。 [启动配置](../compose.yaml) · [环境变量示例](../.env.example)

## 2. 核心接口

| 场景 | 接口 | 行为 |
| --- | --- | --- |
| 登录 | `POST /api/auth/{register,login,refresh,logout}` | 邮箱注册、登录、轮换会话凭据、退出。可选 Google OIDC。 |
| 发起创作 | `POST /api/create/tasks` | 接收 `idea` 和可选附件、会话 ID 或来源任务 ID，返回 HTTP 202、`task_id` 和 `conversation_id`。 |
| 跟踪创作 | `GET /api/create/tasks/{task_id}`、`GET /api/create/tasks/{task_id}/events` | 查询状态和预览链接。SSE 推送阶段和终态，重连可用 `Last-Event-ID`。 |
| 作品与会话 | `GET /api/create/tasks/me/works`、`GET /api/create/tasks/me/conversations`、`GET /api/create/tasks/{task_id}/conversation` | 从作品集找回可用版本，或打开已有会话和轮次。 |
| 发布 | `POST /api/create/tasks/{task_id}/publish` | 发布待预览版本，可提交标题、简介、标签和封面。返回 `game_slug` 和 `version`。 |
| 发现作品 | `GET /api/games`、`GET /api/games/{slug}`、`GET /api/feed/hot` | 读取已发布作品，支持搜索、标签筛选和热榜。 |
| 游玩 | `GET /api/games/{slug}/play`、`POST /api/games/{slug}/plays` | 获取带版本的签名入口。播放器打开后单独提交游玩记录，重试可复用操作 ID。 |

Create 接口要求登录并校验任务归属。Home 和 Play 的公开读取允许访客访问。运行后可在 `http://localhost:8080/api/docs` 查看接口参数。 [认证 API](../backend/app/api/users.py) · [创作 API](../backend/app/api/create.py) · [游戏 API](../backend/app/api/games.py)

## 3. 数据模型

```mermaid
erDiagram
    users ||--o{ external_identities : "绑定"
    users ||--o{ generation_tasks : "创建"
    generation_tasks ||--o{ generation_events : "产生"
    generation_tasks ||--o| game_versions : "生成"
    games ||--o{ game_versions : "包含"
    users ||--o{ game_comments : "发表"
    games ||--o{ game_comments : "收到"
```

- **作品与版本** · `games.slug` 标识作品，`games` 记录当前版本、发布状态和播放入口。`game_versions` 以任务 ID 为主键，保留每次生成的版本号、元数据及对象键。发布时更新作品当前版本。
- **任务、会话与事件** · `generation_tasks.conversation_id` 指向会话首个任务。`generation_events` 以任务 ID 和事件键去重，并按递增事件 ID 提供读取游标。
- **互动** · `game_likes`、`game_favorites` 用用户和游戏的组合键表示当前状态。评论逐条保存，游玩与异步互动用操作 ID 去重。
- **辅助存储** · LangGraph 以任务 ID 在 SQLite 保存检查点。Redis 缓存按会话与角色组织的创作记忆，可由 MySQL 事件重建。MinIO 以对象键关联预览、发布版本和追踪文件。

[业务表定义](../backend/app/repositories/sql) · [启动时补齐字段](../backend/app/repositories/database_init.py)

## 4. Agent 工作流

```mermaid
flowchart TD
    A["创意、可选附件或已有版本"] --> P["策划 · 设计稿与测试步骤"]
    P --> C["开发 · 生成或编辑单文件 HTML"]
    C --> W{"HTML 校验通过？"}
    W -->|"是"| T["测试 · Playwright 操作与断言"]
    W -->|"否"| R{"还有修复次数？"}
    T -->|"通过或测试服务不可用"| V["审核 · 检查内容与安全"]
    T -->|"断言失败"| R
    R -->|"最多修复 3 次"| C
    R -->|"耗尽"| F["任务失败"]
    V -->|"拒绝"| F
    V -->|"通过"| D["保存预览"]
    D --> U["创作者确认发布"]
```

策划产出玩法、视觉要求及 1–5 条测试步骤，其中至少含一项文本断言。开发生成 HTML，继续创作时可读取已有版本并精确替换。测试器执行点击、按键和文本断言。审核通过后，系统保存预览，等待创作者确认发布。

任务主路径为 `pending → generating → preview_ready → published`，执行失败进入 `failed`。服务重启时会扫描未完成任务，并从 SQLite 检查点恢复已有工作流。SSE 面向创作者展示阶段与结果，模型和工具调用详情可用 `docker compose exec -T backend python -m app.create_trace --task <任务ID>` 查看。 [工作流](../backend/app/agent/workflow/graph.py) · [任务与发布服务](../backend/app/services/create.py)

## 5. 远端产物协议

| 产物 | MinIO 对象 | 访问方式 |
| --- | --- | --- |
| 创作预览 | `game-previews/{slug}/v{version}/{task_id}/index.html` | 私有桶。任务归属验证通过后，接口返回有效期 300 秒的 `preview_url`。 |
| 已发布版本 | `games/{slug}/v{version}/{task_id}/index.html` | Play 接口返回 `entry_url`、`expires_in`（300 秒）和 `version`。 |
| 过程产物 | `game-previews/trace/{task_id}/...` | 附件、生成中间稿、测试截图和较大的 JSON 日志存于私有桶。事件通过对象键关联，部分参考图可经代理使用签名地址读取。 |
| 预置游戏与公开附属资源 | `games/{slug}/index.html`、相对路径资源或封面 | HTML 入口需签名。许可扩展名的公开桶附属资源可通过 GET 匿名读取。 |

Create 交付 UTF-8 单文件 `index.html`，上限 768,000 字节，脚本和样式内联。发布会再次校验预览 HTML，再写入公开桶并更新 MySQL 中的当前版本。资源代理保留原始路径、查询串和公开 Host（含端口），由 MinIO 验证 SigV4 签名。预览或播放入口过期时，客户端可向对应 API 重新获取。 [签名入口](../backend/app/services/play.py) · [资源代理](../deploy/game-assets.conf) · [桶初始化](../backend/app/game_storage_init.py)

## 6. 安全设计

- **身份与权限** · 邮箱密码用 Argon2id 存储。前端用 Bearer JWT 调用受保护接口，刷新 Cookie 设置 HttpOnly，HTTPS 配置下启用 Secure。Redis 保存并轮换刷新凭据。相关写接口检查请求来源，任务读取和发布校验归属。Google 登录使用一次性 state、nonce 和 PKCE。 [认证实现](../backend/app/api/users.py) · [请求鉴权](../backend/app/utils/auth.py)
- **游戏与主站隔离** · 游戏由独立来源提供，预览和播放使用沙箱 iframe。部署时应将 `GAME_ASSET_ORIGIN` 保持为独立于主站的来源。资源代理只允许指定路径的 GET，并清除发往 MinIO 的 Cookie。生成 HTML 通过响应头 CSP 限制资源加载和表单提交，并禁止网络连接。 [播放器](../frontend/src/GamePlayer.vue) · [资源策略](../deploy/game-assets.conf)
- **生成执行隔离** · 写入、预览和发布受 HTML 校验约束。工具按角色和参数授权，任务在独立临时目录执行。测试浏览器容器禁用网络，启用只读根文件系统并移除 Linux capabilities。 [HTML 校验](../backend/app/agent/tools/game_html.py) · [工具运行时](../backend/app/agent/tools/runtime.py) · [容器配置](../compose.yaml)

## 7. 已知问题与运行边界

- **创作恢复以单套部署为主。** FastAPI 进程执行生成任务，SQLite 检查点放在本地持久卷。多副本部署时仍需解决统一任务调度和恢复协调。
- **自动测试只覆盖策划列出的操作和断言。** 测试服务超时或不可用时，工作流会标记跳过并交给审核 Agent。审核通过的预览仍需人工操作确认玩法。
- **对象存储和 MySQL 分步提交。** 上传后若数据库提交失败，可能遗留未关联的对象。会话删除清理 MySQL 记录，MinIO 过程产物与 SQLite 检查点需要独立的清理机制。
- **Compose 预置数据与真实创作记录来源不同。** 《星港快递》《图书馆夜巡》《赤湾竞速》由 SQL 和存储初始化导入。要复现真实生成与发布，需配置 DeepSeek 后走一遍 Create。
