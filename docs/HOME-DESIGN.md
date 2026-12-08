# Home 模块设计

Home 提供公开作品目录、搜索、详情、收藏、点赞、评论、游玩计数和热榜。访客可以浏览已发布作品并记录一次 Play 点击。登录后可写入点赞、收藏和评论。本文记录 Home 阶段的后端实现，并说明 Play、Create 接入时需要延续的约定。 [产品需求](PRD.md#32-home)

## 1. 组件与数据归属

| 组件 | 职责 |
| --- | --- |
| FastAPI | 提供作品目录、详情、互动和 Feed 接口。浏览器通过同源代理调用 API。 |
| MySQL | 保存作品及发布状态、互动结果、操作回执、游玩次数和累计热度。 |
| RabbitMQ | 通过 `game.interactions` 传递点赞和评论命令，通过 `game.heat` 传递热度事件。 |
| 互动 Worker | 消费互动命令，在 MySQL 写入业务结果，提交后尝试投递热度事件。 |
| 热度 Worker | 消费热度事件，按发生时间更新 Redis 分钟热度。 |
| Redis 和进程内缓存 | Redis 保存滚动热榜快照和公共卡片数据。API 进程短暂复用已从 Redis 读取的卡片。 |

[Compose 服务定义](../compose.yaml) · [作品路由](../backend/app/api/games.py) · [Feed 路由](../backend/app/api/feed.py)

## 2. 作品目录与接口

游戏 ID 对应代码中的 `slug`，例如 `starport-courier`。它是 `games` 的字符串主键，并直接用于详情路径、互动关联和 Redis 键。基础卡片包含游戏 ID、标题、作者、简介、封面、标签和 UTC 发布时间，以及 `play_count`、`like_count`、`liked` 和 `favorited`。游客的个人互动字段为 `false`。Feed 另外返回来源对应的 `heat_score`。 [游戏模型](../backend/app/models/games.py) · [响应组装](../backend/app/services/games.py)

| 接口 | 访问权限 | 请求和返回 |
| --- | --- | --- |
| `GET /api/games` | 游客可读 | `q` 对标题、简介、标签做子串搜索，`tag` 按完整标签匹配，两者可组合。按发布时间降序、游戏 ID 升序返回数组。支持 `limit`（1–100）和 `offset`。不带参数返回公开目录，使用非空筛选条件或非零偏移且省略 `limit` 时默认取 20 条。 |
| `GET /api/games/{slug}` | 游客可读 | 返回作品详情。不存在或未发布时返回 `404`。 |
| `GET /api/feed/hot` | 游客可读 | `limit` 默认 20，最大 50。按 `source` 选择下一页参数，见第 4 节。 |
| `POST /api/games/{slug}/plays` | 游客可写 | 请求携带单次点击的 UUID `id`，返回累计 `play_count`。同一次点击重试复用原 UUID。 |
| `PUT /api/games/{slug}/favorite` | 登录 | 请求携带布尔值 `favorited`，同步返回设置后的状态。 |
| `GET /api/me/favorites` | 登录 | 返回当前账号收藏且仍公开的作品，支持 `limit` 和 `offset`，默认 20 条。 |
| `PUT /api/games/{slug}/like` | 登录 | 请求携带 UUID `id` 和布尔值 `liked`，返回 HTTP `202` 和 `{id, status}`。 |
| `GET /api/games/{slug}/comments` | 游客可读 | 按评论 ID 倒序，每页最多 20 条。把上一页返回的 `next_before` 作为下一次的 `before`。 |
| `POST /api/games/{slug}/comments` | 登录 | 请求携带 UUID `id` 和 `content`。输入最长 500 字符，清除首尾空白后必须有内容。返回 HTTP `202` 和 `{id, status}`。 |
| `GET /api/game-interactions/{interaction_id}` | 登录 | 按当前账号和操作 UUID 读取 `pending`、`applied` 或 `failed`。尚无该账号的处理回执时返回 `pending`。 |

需要登录的接口使用 Auth Bearer 令牌。允许游客访问的目录、详情和热榜也可携带有效令牌，以返回个人互动状态。提供令牌时会校验其有效性。写入接口校验请求来源。评论列表只显示账号 ID 的简短前缀作为玩家名。 [API 定义](../backend/app/api/games.py) · [鉴权依赖](../backend/app/utils/auth.py) · [Auth 设计](AUTH-DESIGN.md)

## 3. 互动写入与热度

**游玩次数统计的是 Play 点击。** 前端每次主动发起游玩时提交一个 UUID。详情页加载、列表浏览和刷新游戏文件都不会触发这个计数。收藏使用设置目标状态的接口，重复设为相同状态不会重复增加热度。两种操作都先提交 MySQL 再尝试投递热度事件。 [游戏服务](../backend/app/services/games.py) · [事务实现](../backend/app/repositories/games.py)

### 点赞和评论的异步处理

```mermaid
flowchart TD
    Request["API 校验作品和操作"] --> Publish["投递互动命令"]
    Publish -->|确认接收| Queue["game.interactions"]
    Queue --> Worker["互动 Worker"]
    Worker --> Transaction["MySQL 事务写入结果和回执"]
    Publish -->|投递失败| Fallback["API 复用 MySQL 事务"]
    Fallback --> Receipt["返回已提交的操作状态"]
    Transaction --> Heat["尝试发送热度事件"]
    Heat --> HeatQueue["game.heat"]
    HeatQueue --> HeatWorker["热度 Worker 更新 Redis 后确认消息"]
```

正常情况下 API 等待 RabbitMQ 确认接收后返回 `202 pending`，客户端可轮询回执。互动队列启用单活消费者。Worker 检查作品和账号、应用变更，并在同一 MySQL 事务内记录回执和累计热度。事务通过账号和操作 UUID 去重。提交后尝试发布热度事件，再确认原互动消息。 [互动队列](../backend/app/middleware/rabbitmq/game_interactions.py) · [互动 Worker](../backend/app/game_worker.py)

互动发布遇到 RabbitMQ 错误时，API 复用这笔 MySQL 事务同步落库。成功时响应仍为 `202`，返回 `applied`。队列以后重投同一个操作也由原回执去重。不同 UUID 跨异步与降级路径时，实际应用顺序取决于事务执行顺序。例如，故障前积压的点赞可能晚于故障期间直写的取消点赞执行。 [降级实现](../backend/app/services/games.py) · [停机验收](../backend/tests/rabbitmq_fallback_smoke.py)

### 热度规则与可靠性

| 有效行为 | 默认分数 | 加分条件 |
| --- | --- | --- |
| 发起游玩 | 1 | 每个游戏的不同点击 UUID 各计一次。 |
| 点赞 | 3 | 首次或重新设置为点赞，且同一账号、同一游戏距上次点赞加分至少一小时。 |
| 收藏 | 5 | 首次或重新设置为收藏，且同一账号、同一游戏距上次收藏加分至少一小时。 |
| 发表评论 | 4 | 每条成功入库的评论各计一次。同一操作重试只写一次。 |

取消点赞、取消收藏对热度的增量为 0。评论和游客游玩采用操作去重，新的有效操作可继续累计。权重通过 `GAME_HEAT_PLAY_WEIGHT`、`GAME_HEAT_LIKE_WEIGHT`、`GAME_HEAT_FAVORITE_WEIGHT` 和 `GAME_HEAT_COMMENT_WEIGHT` 配置，取值为 1–10000 的整数。 [热度配置](../backend/app/core/game_heat.py) · [计分事务](../backend/app/repositories/games.py)

业务事务内维护的 `games.popularity` 用于累计榜。滚动榜依赖提交后的热度事件，事件包含游戏 ID、操作标识、分数和发生时间。热度 Worker 用 Redis Lua 脚本把事件去重与加分放在一次执行中，成功后才确认消息。Redis 写失败时，Worker 关闭通道，RabbitMQ 可重新投递未确认消息。热度队列中的消息有效期为两小时。 [事件发布](../backend/app/middleware/rabbitmq/game_heat.py) · [热度 Worker](../backend/app/heat_worker.py) · [Redis 计分](../backend/app/middleware/redis/game_heat.py)

RabbitMQ 发布失败或 MySQL 降级直写时，累计分仍随业务事务保存。该次事件可能缺席 Redis 滚动榜，当前实现以发布失败日志和累计榜保留这部分业务结果。 [降级与投递](../backend/app/services/games.py)

## 4. Feed 排序与分页

热度事件按其发生时间归入 UTC 分钟桶。每个桶是一个 Redis ZSet，成员为游戏 ID，分数为该分钟内的加权热度。桶在该分钟结束后保留两小时。首屏合并包含当前分钟在内的 60 个桶，同一游戏的分数相加。快照有效期为两分钟，空榜也会记录快照版本，避免同分钟重复合并。 [热榜实现](../backend/app/middleware/redis/game_heat.py)

| 来源 | 顺序 | 下一页 |
| --- | --- | --- |
| `rolling` | 近 60 个分钟桶热度降序，同分按游戏 ID 的字典序降序。 | 传回原 `as_of` 和上页的 `next_offset`。偏移按快照中的位置计算。下架或缺失的作品会被跳过，并继续向后取作品补齐。快照过期返回 `410`，从首屏重新请求。 |
| `cumulative` | MySQL 累计热度降序，同分按游戏 ID 升序。 | 把返回的 `next_cursor.before_score`、`next_cursor.before_slug` 一起传回。同分时取游戏 ID 大于游标的作品，同时读取分数更低的作品。 |

首屏遇到 Redis 榜单读取失败，或滚动榜没有可展示作品时，返回累计榜。指定滚动快照翻页时，如果 Redis 榜单读取失败，返回 `503`，客户端可重试当前页。使用累计游标时继续查累计榜。同分规则保证每个榜单内部有确定的顺序。累计热度若在两次请求间变化，作品可能越过游标位置。 [Feed 服务](../backend/app/services/feed.py) · [累计榜查询](../backend/app/repositories/games.py)

## 5. 卡片缓存、回源与下架

```mermaid
flowchart TD
    Open["请求 Feed"] --> Rank{"Redis 快照有可展示作品"}
    Rank -->|首屏无数据或榜单故障| Total["查询 MySQL 累计榜"]
    Rank -->|按快照位置取游戏 ID| Cache["读取进程内卡片缓存"]
    Cache -->|缺失项| Redis["Redis MGET"]
    Redis -->|缺失或读取失败| SQL["批量查询 MySQL 公开作品"]
    Cache -->|命中项| Cards["按快照顺序组装卡片"]
    Redis -->|命中项| Cards
    SQL --> Cards
    SQL -->|Redis 可用且查到数据| Fill["响应后回填或预热"]
    Viewer["登录用户批量读取个人状态和实时计数"] --> Cards
```

| 层级 | 内容和策略 |
| --- | --- |
| 进程内 | 复用从 Redis 读到的卡片，TTL 固定为 5 秒，命中时不续期。每个进程最多 1024 条，容量满时驱逐最久未使用的条目。 |
| Redis | `games:metadata:v2:{slug}` 保存公开展示字段和游玩、点赞计数，TTL 为 300 秒加 0–30 秒随机抖动。只对进程内缺失项执行一次 `MGET`。 |
| MySQL | 批量加载缺失项并过滤未发布作品。详情、目录和收藏列表直接查 MySQL。登录用户读滚动榜时还会批量确认可见性，读取实时计数与个人点赞、收藏状态。 |

游客读滚动榜且卡片缓存全命中时无需访问 MySQL。游客看到的计数允许随缓存短暂滞后，直至缓存回源刷新。Redis 卡片读取失败时，用对应的游戏 ID 批量查 MySQL。缓存回填失败只记录日志。 [卡片缓存](../backend/app/middleware/redis/game_metadata.py) · [Feed 组装](../backend/app/services/feed.py)

**冷启动。** 滚动榜首屏卡片全未命中时，先从 MySQL 返回当前页，再后台预热当前页及榜单靠前的作品，候选上限为 100。滚动榜为空时，先返回累计榜首屏，预热剩余名额按最新发布补齐。部分未命中或后续页未命中时只回填缺失项。进程内合并并发预热，Redis 的 30 秒短锁协调不同进程，任务拿锁后复查缓存。 [预热入口](../backend/app/services/feed.py)

**下架。** 运维命令先在 MySQL 将游戏设为 `draft`，提交后删除对应 Redis 卡片。旧榜单快照可以继续使用，卡片未命中后的 MySQL 回源会过滤该游戏。Redis 删除成功后，服务进程已持有的本地条目可保留至其 5 秒 TTL。在途预热与下架可能竞争。Redis 删除失败时，命令报错，游客仍可能读到旧卡片直到缓存过期或重新执行命令。 [下架入口](../backend/app/unpublish_game.py) · [Redis 键删除](../backend/app/middleware/redis/game_metadata.py)

```powershell
docker compose exec backend python -m app.unpublish_game <游戏ID>
```

## 6. MySQL 数据模型

| 表 | 主键或索引 | 保存内容 |
| --- | --- | --- |
| `games` | `slug` 主键，`(status, published_at, slug)` 索引 | 展示字段、`draft/published` 状态、游玩次数和累计热度。 |
| `game_plays` | `(game_slug, id)` 主键 | 单款游戏已处理的 Play 点击 UUID。 |
| `game_likes` | `(game_slug, user_id)` 主键 | 当前点赞关系。点赞数由关系行统计。 |
| `game_favorites` | `(user_id, game_slug)` 主键 | 当前收藏关系。 |
| `game_comments` | 自增 `id` 主键，`(game_slug, id)` 索引 | 评论内容、发表账号和 UTC 时间。 |
| `game_interactions` | `(user_id, id)` 主键 | 点赞或评论的 `applied/failed` 回执及幂等记录。 |
| `game_heat_cooldowns` | `(game_slug, user_id, kind)` 主键 | 点赞或收藏上次获得热度的时间。 |

数据库初始化幂等写入《图书馆夜巡》和《星港快递》两条已发布记录。已有库启动时会补齐 `play_count` 和 `popularity` 字段。 [建表和种子数据](../backend/app/repositories/sql/games.sql) · [数据库初始化](../backend/app/repositories/database_init.py)

## 7. 验收和跨模块衔接

在仓库根目录准备好 `.env`，用新的 Compose 项目名复跑后端验收。两个冒烟脚本一次性向隔离库和 Redis 写入样例数据。 [环境准备](../README.md)

```powershell
docker compose -p starplay-home-verify up -d --build --wait backend game-worker heat-worker
docker compose -p starplay-home-verify cp backend/tests backend:/tmp/backend-tests
docker compose -p starplay-home-verify exec -T -e PYTHONPATH=/app backend python /tmp/backend-tests/home_smoke.py
docker compose -p starplay-home-verify exec -T -e PYTHONPATH=/app backend python /tmp/backend-tests/feed_metadata_smoke.py
```

| 验收入口 | 既有验证结果 |
| --- | --- |
| [Home 冒烟测试](../backend/tests/home_smoke.py) | 搜索和标签组合、并发游玩去重、互动写入、计分、热榜快照及 Redis 故障降级通过。 |
| [Feed 缓存冒烟测试](../backend/tests/feed_metadata_smoke.py) | 本地 5 秒 TTL、只批量查缺失游戏、并发预热、回源和下架过滤通过。 |
| [RabbitMQ 停机测试](../backend/tests/rabbitmq_fallback_smoke.py) | 隔离环境停掉 RabbitMQ 后，点赞、取消点赞和评论成功写入 MySQL。恢复后重投同一操作只生效一次。先在停机时运行 `offline`，再在恢复后运行 `replay`。 |
| [Feed 基准](../backend/tests/feed_metadata_benchmark.py) | 游客热榜的 Redis 卡片缓存路径在 120 款游戏、每页 20 款、300 次缓存命中的隔离基准中执行了 0 次 MySQL 查询，服务层 P95 为 1.28 ms。这是引入 5 秒进程内缓存前的测量。 |

**Play 接入对应 HOME-02。** 卡片已有游戏 ID 和展示字段。Play 通过游戏 ID 定位发布产物，接上游客可运行的入口，再完成「点击卡片、远端加载、实际游玩」验收。Play 点击可复用现有计数接口，失败重试沿用同一点击 UUID。 [Play 验收](PRD.md#33-play)

**Create 接入对应 HOME-03。** 当前仓库有 3 个样例游戏文件，Home 的种子数据包含其中 2 款。完整验收要求首页至少展示 3 款，并有至少 1 款经 Create 生成和发布。Create 发布需要写入公开作品元信息和 Play 可解析的产物引用。 [样例目录](../examples/games) · [Home 验收](PRD.md#32-home) · [Create 发布要求](PRD.md#34-create)
