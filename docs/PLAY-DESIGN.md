# Play 模块设计

游客从作品卡片打开 `/games/{slug}`，在详情页点击「开始游玩」。平台根据 MySQL 中的发布记录找到 HTML 入口，由浏览器经 Nginx 从 MinIO 加载并运行游戏。游戏本身负责规则、操作说明与局内状态，平台负责开始、重新加载、全屏、退出和返回首页。 [产品需求](PRD.md#33-play) · [详情页](../frontend/src/Discover.vue) · [播放器](../frontend/src/GamePlayer.vue)

## 加载流程

```mermaid
sequenceDiagram
    actor Player as 游客
    participant Web as Vue 播放器
    participant API as FastAPI
    participant DB as MySQL
    participant Proxy as Nginx 资源代理
    participant Store as MinIO
    Player->>Web: 点击开始游玩
    Web->>API: GET /api/games/{slug}/play
    API->>DB: 查询已发布作品的入口对象键
    DB-->>API: 返回 entry_object_key
    API-->>Web: 返回有效期 5 分钟的入口 URL
    Web->>Proxy: 用签名 URL 检查 HTML，Range bytes=0-0
    Proxy->>Store: 转发原始路径、查询串和 Host
    Store-->>Proxy: 校验签名并返回对象状态
    Proxy-->>Web: 返回 HTTP 状态和 Content-Type
    alt 入口可读且为 HTML
        Web->>Proxy: iframe 导航到签名 URL
        Proxy->>Store: 读取完整 HTML
        Store-->>Web: 经 Nginx 返回 HTML
        Note over Web,Store: 浏览器按相对路径请求附属资源，在 iframe 内运行游戏
    else 签发失败或入口不可读
        Web-->>Player: 在播放器中央显示游戏加载失败
    end
```

## 游戏文件与数据

| 位置 | 内容 |
| --- | --- |
| MySQL `games` | `slug` 是作品主键，`status` 控制公开访问，`entry_object_key` 保存桶内的 HTML 对象键。签名 URL 在请求时生成。 |
| MinIO `games` 桶 | 存放已发布的游戏文件。对象键形如 `starport-courier/index.html`，同一款作品的文件位于其 `slug` 前缀下。 |
| Nginx 资源代理 | 将公开请求路径 `/games/<slug>/...` 转发给内部 MinIO。公开 URL 的第一段 `games` 对应桶名。 |

游戏以独立 Web 文件交付，可在入口 HTML 中内联代码，也可通过 `./assets/...` 等相对路径引用资源。浏览器解析相对路径时会发出独立请求，入口 URL 的签名查询串不会随资源请求传递。桶策略允许匿名读取指定扩展名的附属文件，如 JS、CSS、图片和音频。HTML 入口需要签名，桶列表不开放。草稿和私有预览需要独立的存储访问方案。 [作品表](../backend/app/repositories/sql/games.sql) · [桶策略及文件初始化](../backend/app/game_storage_init.py)

Compose 先启动 MinIO，再运行一次 `game-storage-init` 上传缺失的样例对象。MySQL 初始化补齐样例记录及空的入口字段，已有记录的其他字段和已有对象会保留。仓库随附星港快递、图书馆夜巡和赤湾竞速三款样例。 [数据库初始化](../backend/app/repositories/database_init.py) · [样例文件](../examples/games)

## 入口签发与播放状态

| 接口 | 行为 |
| --- | --- |
| `GET /api/games/{slug}/play` | 游客可调用。FastAPI 查 MySQL 的已发布记录，校验对象键位于作品自身前缀下，再返回 `entry_url` 与 `expires_in`（300 秒）。响应使用 `Cache-Control: no-store`。作品或入口未配置时返回 `404`，入口配置无效时返回 `503`。 |
| `POST /api/games/{slug}/plays` | 播放器在入口检查通过并打开播放器后异步提交点击 UUID。计数失败时可复用同一 UUID 重试，工具栏的「重新加载」不会创建新的游玩记录。 |

[Play API](../backend/app/api/games.py) · [签发逻辑](../backend/app/services/play.py) · [游玩计数](HOME-DESIGN.md)

- **开始和加载**。封面显示「开始游玩」，签发及入口检查期间显示「正在获取游戏入口…」。播放器校验 URL 的协议与路径，再请求 HTML 的第一个字节，读取 HTTP 状态及内容类型。入口检查超时为 10 秒。
- **加载失败**。签发失败、入口 URL 无效、HTML 不可读或入口检查超时，均在封面中央显示「游戏加载失败」并提供「重试游玩」。重试会重新请求签名。
- **运行与退出**。浏览器用沙箱 `iframe` 运行 HTML，附属资源由浏览器按需加载。玩家可重新加载、切换全屏、退出到封面，或使用详情页的返回首页入口。入口检查覆盖 HTML 可达性。局内脚本异常和附属资源故障取决于游戏自身的处理，当前页面未接收游戏就绪事件。

[播放器实现](../frontend/src/GamePlayer.vue)

## 资源代理与运行隔离

签名使用 `GAME_ASSET_ORIGIN` 指定的浏览器可访问地址。Nginx 保留 URL 的原始路径、签名查询串以及包含端口的 `Host`，由 MinIO 验证 SigV4 和有效期。本地站点使用 `http://localhost:8080`，资源代理使用 `http://127.0.0.1:8081`。生产环境需配置浏览器可访问的独立资源域，并确保 TLS 终止后的代理仍保留签名所需的请求信息。

资源代理的 `/games/` 路径接受 GET，拒绝桶列表等其他路径。代理不向 MinIO 转发 Cookie。入口检查请求不携带凭据，代理给资源响应加上跨域读取头（错误响应也携带该头），播放器才能识别远端的 `404` 或 `403`。嵌入的 `iframe` 允许脚本及指针锁，采用 `no-referrer` 且不授予同源权限。 [Compose 配置](../compose.yaml) · [Nginx 配置](../deploy/game-assets.conf) · [环境变量](../.env.example)

## 本地复现与验收

在根目录按 [README](../README.md) 配置环境变量并运行 `docker compose up --build`。从首页打开一款样例，点击「开始游玩」。在浏览器 Network 中可以看到签名接口、到 8081 端口的入口检查请求、以及随后由 `iframe` 发起的 HTML 导航请求。

| 验收场景 | 验证结果 |
| --- | --- |
| 三款样例免登录游玩 | Playwright 确认三个 HTML 导航均返回 `200`。分别验证了星港快递启用方向控制、图书馆夜巡切换场景、赤湾竞速发车进入仪表界面。退出后均回到封面。 |
| HTML 入口缺失 | 本地手测作品 `play-missing-entry-test` 的签名接口正常，远端 HTML 请求返回 `404`。浏览器确认提示出现在播放器中央，重试会重新请求并再次显示提示。该作品由本地验收数据提供。 |
| 资源访问规则 | Compose 联调已验证无签名和已过期的 HTML 返回 `403`，无签名的附属 JS 可加载。 |

Create 生成、预览和发布的端到端联动按 Create 的验收流程执行。 [Create 产品需求](PRD.md#34-create)
