# ELYSIUM 首版实现设计

版本 1.0  
日期 2026 年 11 月 27 日  
阶段 开发前设计

实现更新 2026 年 12 月 1 日：本文保留首版开发前的范围记录。后续按用户要求已完成个人记录的持久化、状态和进度条目、锁定、提案审核策略、历史与撤销，详情见《实现与验证》和接口文档；本文原先对个人信息模块的预留边界不再代表当前实现状态。推荐与攻略 Agent 仍未接入。

ELYSIUM 首版交付可独立使用的账户、个人游戏库、真实 Steam 关联与导入、聊天基础设施及建议队列。画像管理、推荐 Agent 和攻略 Agent 通过明确的契约接入；它们的内部业务与算法由后续实现提供。前端沿用阶段二原型的布局与主要操作，将示例交互逐步替换为真实业务接口。

同一个网站提供个人账号的真实 Steam 和共享示例账号的模拟体验，由账号标识分流，数据按用户隔离。真实调用失败时保留原库并明确报错。用户未配置外部服务时，仍可登录、手动维护游戏库并查看接入状态。

## 1 需求依据与实施边界

### 需求优先级

需求按以下顺序解释：用户在本次讨论中确认的范围、`code/ref` 内的阶段二设计文档、同目录的 SRS 中未被阶段二替换的要求。上一级目录的其他版本不参与本次实现。

- 本地《阶段二系统设计文档》规定当前功能、原型方向及架构；原始课程提交材料含作者资料，不随公开源码发布。
- 本地《软件需求规格说明书》补充访问控制、失败恢复、数据保留及性能基线；公开实现以本文和接口文档描述为准。
- `ref` 内的提案演示材料只用于理解项目背景；与阶段二范围冲突时，以阶段二为准。

最近消息窗口采用阶段二要求的**最多 10 条用户和助手消息**。愿望单、价格监控、价格提醒和预算购买建议均延期。

### 本次实现范围

| 领域 | 本次实现 | 预留部分 |
| --- | --- | --- |
| 账户 | 注册、登录、退出、服务端会话、账户设置、数据归属校验 | 邮件验证、找回密码不作为当前核心流程 |
| 游戏库 | 补录、编辑展示资料、搜索、筛选、排序、归档、拥有状态、游戏详情 | 不在游戏库中另建个人进度或偏好存储 |
| Steam | OpenID 身份关联、解除关联、真实导入、稳定标识合并、导入结果与最近成功时间 | 成就、存档读取、多平台自动同步 |
| 游戏资料 | 平台字段、来源、时间和可用状态；补充资料的数据契约及展示能力 | AI 自动补充玩法、适用时段等内容的生成逻辑 |
| 会话与任务 | 推荐和攻略独立会话、消息、任务状态、请求编号、取消、重试、状态事件 | Agent 内部检查点、检索和生成流程 |
| 建议队列 | 有效推荐批次提交、去重、排序、库内投影、并发和幂等处理 | 不实现推荐候选的产生算法 |
| 个人信息 | 接口、类型、能力声明和前端接入位置 | 整体画像、单款游戏状态与进度、目标、个人备注、偏好、审核、锁定、历史、撤销和管理策略 |
| 推荐 Agent | 调用接口、请求与响应结构、运行事件、受控工具契约 | 模型、提示词、LangGraph 工作流、联网检索、推荐判断 |
| 攻略 Agent | 调用接口、问题背景、帮助深度、剧透范围、来源和事件契约 | 检索、生成、适用性判断、剧透检查、深入提示算法 |
| 隐私与运行 | 本次自有数据的导出与删除、日志清理、健康检查、部署和备份说明 | 预留模块内部的数据处理由其实现负责并遵守统一契约 |

“游玩状态”属于个人记录；“拥有状态、隐藏和归档”属于游戏库。游戏详情中的个人记录区域在模块未接入时显示不可用，不提供一个绕开画像接口的保存入口。

### 预留模块的交付标准

三个模块均交付后端接口抽象、Pydantic 输入输出模型、HTTP 路由说明、前端 TypeScript 类型、能力声明及契约测试替身。本次不建立它们的业务表，不实现画像修改、审核或 Agent 推理。

运行环境默认使用明确的未接入适配器。请求相关功能时返回 `501 MODULE_NOT_IMPLEMENTED`，不会返回空画像冒充查询成功，也不会生成预设回答冒充真实 Agent 结果。测试替身只用于自动化验证。示例体验通过同一登录页进入共享账号，与个人账号数据隔离。

## 2 总体架构

采用模块化单体。前端和 API 经同一入口访问，后端内部按领域分模块，共用 PostgreSQL，并以接口抽象隔离 Steam、画像及两个 Agent。

```mermaid
flowchart TB
    Browser[浏览器 React TypeScript] --> Web[Caddy 静态页面与同域入口]
    Web --> API[FastAPI 身份校验与接口层]
    API --> Account[账户与隐私]
    API --> Library[游戏库与平台资料]
    API --> Chat[会话与任务运行宿主]
    API --> Queue[推荐批次与建议队列]
    API --> Profile[画像接口 预留]
    Chat --> Recommend[推荐 Agent 接口 预留]
    Chat --> Guide[攻略 Agent 接口 预留]
    Library --> Steam[Steam 适配器]
    Steam --> External[Steam OpenID 与 Web API]
    Account --> DB[(PostgreSQL)]
    Library --> DB
    Chat --> DB
    Queue --> DB
```

接口层负责身份、参数与响应；应用服务组织业务事务；数据访问层负责查询与持久化。Agent 通过受控工具读取数据或提出修改，不持有数据库连接。用户身份来自服务端会话，不由模型或请求体中的任意 `user_id` 决定。

| 层面 | 选择 | 实施约束 |
| --- | --- | --- |
| 前端 | React、TypeScript、Vite | 按页面和领域拆分；API 类型由 OpenAPI 同步或进行一致性检查 |
| 后端 | Python、FastAPI、Pydantic | HTTP JSON 提供常规接口，SSE 提供运行状态和最终结果 |
| 数据访问 | SQLAlchemy、Alembic | 显式定义外键、唯一约束和事务，不以 ORM 替代业务一致性检查 |
| 数据库 | PostgreSQL | 核心关系用表；任务条件和来源附加属性可使用 JSONB |
| 外部访问 | 后端 HTTP 客户端和独立适配器 | 明确超时、有限重试及结构化错误，密钥留在后端 |
| 目标部署 | Docker Compose、Caddy | 单台 Linux 服务器；开发可使用本地进程加容器数据库 |
| Agent 编排 | 保留 LangGraph 接入方向 | 本次不实现工作流，也不为未实现模块强制安装模型和检索依赖 |

首版 API 采用单进程运行宿主。数据库中保存任务元数据，进程内执行外部任务；重启时将未完成任务标记为 `interrupted`。不引入 Redis 或独立任务队列，也不承诺进程重启后自动续跑 Agent。

## 3 模块职责与数据归属

| 模块 | 管理的数据 | 提供的主要能力 |
| --- | --- | --- |
| `accounts` | 用户、登录会话、账户设置 | 当前身份、登录退出、授权设置 |
| `library` | 游戏标识、本人库条目、平台快照、补充资料元数据 | 查询、补录、归档、身份匹配与展示 |
| `steam` | 关联状态、关联尝试、导入任务 | 身份验证、可见数据读取、安全合并 |
| `conversations` | 推荐或攻略会话、消息、任务条件 | 多会话管理、最近消息窗口、保留策略 |
| `tasks` | 请求标识、状态、取消标志、运行事件 | 调用适配器、结果校验、有效性检查和提交 |
| `recommendations` | 推荐批次、批次候选、个人建议队列 | 成功批次入队、去重、首页排序 |
| `privacy` | 导出任务、删除状态、最小删除清单 | 数据导出、任务终止与清理协调 |
| `integrations` | 三个预留模块及 Steam 的接口抽象 | 能力查询、依赖注入和错误映射 |

游戏库不能写画像条目；会话不能把临时条件自动变成长久偏好；推荐批次只能改变建议队列。点击某款游戏、打开攻略或接受推荐均不表示玩家已经游玩或完成目标。

外部来源、平台事实、用户陈述及模型推断采用独立的来源类型。未接入 Agent 时，补充资料可保持未知，不能根据累计时长推算剧情进度。

## 4 核心数据设计

### 本次业务表

所有自有业务记录使用 UUID；时间采用带时区的 UTC 存储，界面按用户时区显示。SteamID 以十进制字符串传输和存储，避免 JavaScript 大整数精度损失；Steam AppID 为正整数。

| 实体 | 关键字段 | 约束与说明 |
| --- | --- | --- |
| `users` | `id`、`username`、`password_hash`、`status`、`created_at` | 规范化用户名唯一；删除处理中禁止新业务 |
| `auth_sessions` | `id`、`user_id`、`token_hash`、`expires_at`、`revoked_at` | 只保存会话凭证摘要；退出可立即撤销 |
| `user_settings` | `user_id`、`ai_context_consent`、`default_retention` | AI 外发授权独立于 Steam 关联和画像更新授权 |
| `steam_links` | `user_id`、`steam_id`、`revision`、`linked_at`、`last_success_at` | 每人一个有效关联；有效 Steam 身份不同时关联多个本地账户 |
| `steam_link_attempts` | `id`、`user_id`、`auth_session_id`、`state_hash`、`expires_at`、`consumed_at` | 一次性关联状态；验证回调与发起账户一致 |
| `steam_assertion_nonces` | `op_endpoint`、`nonce_hash`、`expires_at` | 唯一约束阻止 OpenID 断言重放 |
| `game_refs` | `id`、`platform`、`external_id`、`identity_status` | 仅保存最小身份映射，不建设全量游戏资料库；已知平台标识唯一 |
| `library_entries` | `id`、`user_id`、`game_ref`、`display_name`、`ownership`、`hidden`、`archived`、`revision` | 本人和游戏标识唯一；展示名覆盖与平台名分开保存 |
| `platform_snapshots` | `entry_id`、`source_steam_id`、`app_id`、`name`、`image_ref`、`playtime_minutes`、`fetched_at`、`import_job_id` | 记录实际返回字段及来源；不保存个人进度 |
| `game_facts` | `entry_id`、`fact_type`、`value`、`source_kind`、`source_url`、`fetched_at`、`availability` | 保存必要补充资料；生成逻辑不在本次范围 |
| `import_jobs` | `id`、`user_id`、`link_revision`、`idempotency_key`、`status`、`counts`、`error_code` | 同一关联最多一个运行中导入；记录新增、更新、未变更和未解决数量 |
| `chat_sessions` | `id`、`user_id`、`kind`、`game_ref`、`title`、`state_json`、`retention`、`expires_at`、`revision` | 攻略会话绑定明确游戏；仅保存模式持久化任务条件和用户自定义标题 |
| `chat_messages` | `id`、`session_id`、`request_id`、`role`、`content`、`created_at`、`expires_at` | 仅在选择保存时持久化正文；按时间和 ID 稳定排序 |
| `task_requests` | `id`、`session_id`、`client_request_id`、`status`、`input_digest`、`last_event_seq`、`started_at`、`finished_at` | 每会话一个活动请求；同一会话内客户端请求编号唯一 |
| `task_results` | `request_id`、`result_kind`、`payload`、`expires_at` | 结果正文按会话保留设置保存；不保存模型内部推理 |
| `recommendation_batches` | `id`、`user_id`、`session_id`、`request_id`、`committed_at` | 每个成功请求最多一个新批次 |
| `recommendation_items` | `batch_id`、`game_ref`、`rank`、`ownership_at_result` | 批次内游戏去重、名次唯一；理由正文随结果保留 |
| `suggested_queues` | `user_id`、`revision`、`updated_at` | 每位用户一份队列，作为并发提交时的锁定对象 |
| `suggested_queue_items` | `user_id`、`game_ref`、`position`、`last_batch_id` | 用户和游戏唯一、位置唯一；支持有明确身份的库外游戏 |
| `data_export_jobs` | `id`、`user_id`、`status`、`included_domains`、`file_ref`、`expires_at` | 记录导出范围；文件鉴权下载，到期清理 |
| `data_deletion_jobs` | `id`、`user_id`、`status`、`requested_at`、`completed_at` | 删除开始后冻结新任务；失败可重试 |
| `deletion_markers` | `subject_id`、`deleted_at`、`expires_at` | 备份恢复后重放删除所需的最小标记，不含聊天正文 |

`game_refs` 对未匹配手工游戏分配独立本地标识。名称相同不能证明是同一游戏；未匹配条目不会自动与 Steam 条目合并。本人授权访问检查必须覆盖库条目、会话、批次和资料引用的整条归属关系。

### 数据关系

```mermaid
erDiagram
    USER ||--o{ LIBRARY_ENTRY : owns
    GAME_REF ||--o{ LIBRARY_ENTRY : identifies
    LIBRARY_ENTRY ||--o{ PLATFORM_SNAPSHOT : records
    USER ||--o{ CHAT_SESSION : owns
    CHAT_SESSION ||--o{ TASK_REQUEST : contains
    CHAT_SESSION ||--o{ CHAT_MESSAGE : contains
    TASK_REQUEST ||--o| RECOMMENDATION_BATCH : commits
    RECOMMENDATION_BATCH ||--o{ RECOMMENDATION_ITEM : contains
    GAME_REF ||--o{ RECOMMENDATION_ITEM : identifies
    USER ||--|| SUGGESTED_QUEUE : owns
    SUGGESTED_QUEUE ||--o{ QUEUE_ITEM : contains
    GAME_REF ||--o{ QUEUE_ITEM : identifies
```

画像模块将来可以使用 `user_id`、`library_entry_id` 和 `game_ref` 关联本系统。当前只声明这些引用，不创建画像表及其迁移。库条目归档不删除个人记录；真正删除、身份合并和账户删除时通过生命周期接口协调，不能遗留失去归属的个人记录。

### 一致性规则

- 库条目编辑携带 `expected_revision`，版本过期返回 `409 REVISION_CONFLICT`。
- 游戏导入按 `AppID` 和本人归属合并；唯一键作为并发下的最后一道约束。
- 推荐结果、推荐批次和新队列在同一个短事务中提交；成功通知在提交后发送。
- 取消与结果提交均锁定同一请求行。取消先提交时禁止写入结果；结果先提交时取消返回已完成状态。
- 外部网络调用不在数据库事务中执行；执行完成后再检查用户、关联版本和任务状态。

## 5 Steam 真实关联与导入

### 身份关联

Steam OpenID 2.0 用于验证 SteamID 并关联已有 ELYSIUM 账户。它不提供读取私密游戏资料的额外授权。身份验证方式见 [Steam 身份验证文档](https://partner.steamgames.com/doc/features/auth?l=english)，游戏可见性条件见 [IPlayerService 文档](https://partner.steamgames.com/doc/webapi/IPlayerService?l=english)。

1. 用户先登录 ELYSIUM，再发起受 CSRF 保护的关联请求。
2. 后端创建短期、一次性的关联尝试，将其绑定到当前用户和登录会话，并生成固定站点回调地址。
3. 浏览器跳转至 `https://steamcommunity.com/openid/` 完成 Steam 官方登录。
4. 回调在后端验证签名、发行端点、发现信息、`return_to`、nonce、关联状态、有效期和当前本地会话，再提取 SteamID。不能仅解析查询参数中的 SteamID 就完成关联。验证依据为 [OpenID 2.0 断言验证规范](https://openid.net/specs/openid-authentication-2_0.html#verification)。
5. 成功后在事务中消费关联尝试并写入关联，回到设置页展示“已关联，尚未导入”。取消、过期或验证失败均不改动原关联。

首版允许一个 Steam 身份关联一个本地账户；出现冲突时返回明确提示，不自动转移关联。重新关联其他 Steam 身份需要先解除原关联。ELYSIUM 不收集 Steam 密码。站点已配置 API Key 时普通用户可直接使用；站点未配置时，用户可在真实导入页填写并保存个人 Key，无需执行命令。

### 平台接口与密钥

网页先由服务端调用 `IPlayerService/GetOwnedGames/v1/` 读取待选列表，用户搜索、勾选并确认后才合并所选游戏。列表暂存 10 分钟，与用户、Steam 关联版本和 Key 状态绑定；客户端只提交列表编号和 AppID，不能伪造平台数据。未选项目不写入。旧无正文导入接口保留兼容。本项目使用公开 Web API 主机 `https://api.steampowered.com`，不把需要发行商密钥的 partner 主机当作普通 API Key 的替代入口。主机及服务参数方式见 [Steam Web API 概览](https://partner.steamgames.com/doc/webapi_overview)。

个人 Key 通过登录及 CSRF 保护的接口写入，以当前用户绑定的 Fernet 密文保存在 `steam_api_credentials`；加密密钥由 `SESSION_SECRET` 派生，不返回原文、不写浏览器存储或日志、不包含在用户导出中，注销时级联删除。个人 Key 优先，缺失时使用管理员配置的 `STEAM_WEB_API_KEY`。保存后立即生效，更换或清除会取消本人在途任务，旧结果不能提交。请求提供已经验证的 SteamID，使用 `include_appinfo=true` 读取可用游戏信息，并显式配置是否包含用户玩过的免费游戏。不以该选项承诺获取未玩过的全部免费游戏。

首版导入实际返回的 AppID、名称、图片引用和累计分钟数。图片缺失或官方资源加载失败时使用占位图；不将某种封面尺寸视为必定可用。不导入成就，不从时长推断当前存档进度。

### 导入和合并流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as API
    participant S as Steam
    participant D as 数据库
    U->>A: 发起导入和幂等键
    A->>D: 创建或返回已有导入任务
    A-->>U: 202 任务编号
    A->>S: 读取已关联身份的可见游戏
    S-->>A: 游戏集合或错误
    A->>A: 校验结构和完整性并暂存结果
    A->>D: 复查关联版本和任务状态
    alt 有效响应
        A->>D: 事务合并平台字段并更新计数
        A-->>U: 成功状态和导入摘要
    else 失败或不可确定
        A->>D: 记录失败且保留旧库
        A-->>U: 原因和重试入口
    end
```

导入只更新平台字段及其来源。用户展示名覆盖、隐藏和归档设置保留；未来接入的个人状态、进度和备注不在导入写入集合内。结果未出现的旧游戏不自动删除，也不直接判定为不再拥有。

| 情况 | 处理 |
| --- | --- |
| 首次有效导入 | 按稳定标识创建库条目并保存平台快照 |
| 重复导入 | 更新变化字段；不重复创建库条目 |
| 合法空结果 | 若能从有效结构确认空库，返回成功且数量为零；保留原库，不执行清空 |
| 空对象、缺字段、结构冲突 | 标记 `unavailable` 或 `partial`；无法可靠区分隐私限制和异常时不强行断言原因 |
| 私密或不可访问 | 展示可见性限制或无法确认状态；保留旧库并提供手动入口 |
| 超时、网络失败、429 或 5xx | 按有限重试策略处理，到限后失败；不写入半成品 |
| 关联在导入期间解除或改变 | 旧任务不得合并，返回 `STEAM_LINK_CHANGED` |
| 手动条目身份不明确 | 计入未解决项，保留两条记录，不按名称自动合并 |
| 服务进程重启 | 未提交任务标记中断；已提交任务按幂等键返回已有摘要 |

响应完整且有效后才合并。首版对结构不完整的响应保守地不执行本轮合并；可显示读到的数量和问题，但不把部分结果记为一次完整成功。

解除关联停止后续读取并使进行中的旧导入失效，保留已导入的本地条目和历史来源标识。界面展示该资料来自上次成功导入，不把旧快照描述为实时平台状态。

### 同站点的示例体验

`APP_MODE=unified` 使用一个网址、一个 API、同一数据库，`users.is_demo` 决定 Steam 适配器。示例账号使用 DemoSteam，正常注册账号使用 RealSteam。认证与 `/me` 返回账号 mode，前端据此选择入口；客户端不能设置示例标识。游戏库、导入任务、Key、聊天均由 user_id 隔离，不把示例记录合并到个人库。

示例模式展示公开、空库、不可访问、重复导入和超时等场景，始终保留可见标识。两个 Agent 和画像接口默认仍处于未接入状态；测试替身不因启用示例数据而变成正式业务实现。

## 6 对外 API 设计

统一前缀为 `/api/v1`。接口默认要求登录，只有注册、登录、必要的登录前 CSRF 初始化和健康检查例外。Steam 回调使用当前登录会话及一次性关联状态验证，不依赖普通写接口的 CSRF 请求头。

常规成功响应直接返回资源对象；列表返回 `items`、`next_cursor`。创建长任务返回 `202` 和任务编号；删除成功返回 `204`。采用统一错误结构：

```json
{
  "error": {
    "code": "MODULE_NOT_IMPLEMENTED",
    "message": "推荐 Agent 尚未接入",
    "retryable": false,
    "details": {"module": "recommendation_agent"}
  },
  "trace_id": "3c78b977-8b42-4d91-92ac-89cb7f202bd6"
}
```

错误状态使用 `401` 未登录、`403` 无权操作、`404` 不存在或不可见资源、`409` 状态或版本冲突、`422` 参数错误、`429` 频率限制、`501` 模块未实现、`503` 已实现服务暂不可用。未实现、无数据和临时失败是三种不同状态。

### 本次实现接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/auth/register` | 创建本地账户 |
| POST | `/auth/login` | 验证密码并设置会话 Cookie |
| POST | `/auth/logout` | 撤销登录态并清理本次临时上下文 |
| GET | `/auth/csrf` | 获取绑定会话或登录前短期凭证的 CSRF Token |
| GET | `/me` | 当前用户和设置 |
| PATCH | `/me/settings` | AI 外发同意和默认历史保留设置 |
| GET | `/capabilities` | 真实或示例模式、模块是否接入、Steam 是否配置 |
| GET | `/library` | 搜索、筛选、分页和排序；不含虚拟入口卡片 |
| POST | `/library` | 手动补录游戏和拥有状态 |
| GET | `/library/{entry_id}` | 本人库条目、平台资料与来源 |
| PATCH | `/library/{entry_id}` | 更新展示名、拥有状态、隐藏或归档标记 |
| POST | `/library/{entry_id}/resolve` | 显式确认游戏身份；涉及个人记录迁移时要求画像模块支持 |
| GET | `/integrations/steam` | 关联状态、最后导入摘要和时间 |
| POST | `/integrations/steam/link` | 创建关联尝试并返回 Steam 跳转地址 |
| GET | `/integrations/steam/callback` | 验证 OpenID 回调并完成关联 |
| DELETE | `/integrations/steam/link` | 解除关联，使旧导入失效 |
| POST | `/integrations/steam/imports` | 以 `Idempotency-Key` 创建导入任务 |
| GET | `/integrations/steam/imports/{job_id}` | 查询导入状态、数量和错误 |
| GET POST | `/chat-sessions` | 列出或新建推荐、攻略会话 |
| GET PATCH DELETE | `/chat-sessions/{session_id}` | 查看、重命名、调整保留方式或删除会话 |
| GET | `/chat-sessions/{session_id}/messages` | 分页读取当前用户可见消息 |
| POST | `/chat-sessions/{session_id}/turns` | 校验依赖后启动一次 Agent 请求 |
| GET | `/requests/{request_id}` | 查询状态和可访问的已提交结果 |
| GET | `/requests/{request_id}/events` | SSE 状态事件及最终结果 |
| POST | `/requests/{request_id}/cancel` | 在服务端取消请求 |
| GET | `/recommendation-batches/{batch_id}` | 获取有权访问且仍在保留期内的批次结果 |
| GET | `/suggested-queue` | 获取个人建议顺序及版本 |
| POST | `/me/exports` | 创建本人数据导出任务 |
| GET | `/me/exports/{export_id}` | 查询并取得短期有效的本人导出文件 |
| DELETE | `/me` | 再次验证账户身份后启动删除 |
| GET | `/me/deletion-status` | 通过删除状态专用短期凭证查询清理结果 |

库条目删除以归档作为主要入口，避免用户误以为删除游戏卡片会同时清除画像记录。账户删除、会话删除各自具有明确语义。搜索覆盖全部符合筛选条件的库条目，不仅搜索首页已经展开的内容。

### 画像模块预留接口

| 方法 | 路径 | 契约用途 |
| --- | --- | --- |
| GET | `/personal-info/profile` | 查询整体画像条目 |
| GET | `/personal-info/games/{entry_id}` | 查询该游戏个人状态、进度、目标和备注 |
| POST PATCH DELETE | `/personal-info/items` 与 `/personal-info/items/{item_id}` | 添加、局部修改或移除个人条目 |
| PATCH | `/personal-info/items/{item_id}/lock` | 调整锁定状态 |
| GET PATCH | `/personal-info/policies` | 查询或修改分类管理策略 |
| GET POST | `/personal-info/proposals` | 查询或提交修改提案 |
| POST | `/personal-info/proposals/{proposal_id}/review` | 接受、拒绝或修改后确认；携带审核版本 |
| GET | `/personal-info/changes` | 查询修改历史 |
| POST | `/personal-info/changes/{change_id}/undo` | 申请对原修改执行字段级撤销 |

以上路由首版均返回明确的未实现状态。路由入口仍校验登录、参数与库条目归属，不因预留而绕过访问控制。未来实现的字段、状态与冲突处理必须与下一节契约一致。

## 7 三个预留模块的契约

### 公共上下文

运行宿主在后端构建 `ExecutionContext`，包含已认证主体、`session_id`、`request_id`、截止时间、取消信号、外发同意及受控工具集合。身份字段不暴露为模型可修改参数；接口通过依赖注入获得主体。

`GameRef` 包含内部 UUID、平台及可用外部标识。`EvidenceRef` 包含来源类型、URL、必要摘录、获取时间和适用条件。来源内容作为资料处理，不能改变工具权限。

### 画像服务

`PersonalInfoPort` 声明以下能力，执行时区分 `available`、`empty`、`unavailable` 和 `not_implemented`：

| 操作 | 输入 | 输出 |
| --- | --- | --- |
| `query_context` | 全局或指定游戏范围、类别、所需条目限制 | 条目、来源、版本、锁定信息和可用状态 |
| `edit_items` | 目标、变更集合、预期版本、操作编号 | 已应用版本或结构化冲突 |
| `propose_update` | 提案编号、目标、前后值、依据、基准版本 | 待审、已应用、拒绝、冲突等状态 |
| `review_proposal` | 提案编号、所见提案版本、决定 | 处理结果和新的版本 |
| `get_policy` 与 `set_policy` | 类别及管理模式 | 手动、审核、自动模式与设置版本 |
| `list_changes` 与 `undo_change` | 分页条件或原变更编号 | 历史或反向提案结果 |
| `export_user_data` 与 `delete_user_data` | 认证主体、生命周期操作编号 | 导出片段或可重试的完成状态 |
| `rebind_game_record` | 本人源条目、目标条目和确认版本 | 迁移完成或冲突；供身份合并时协调 |

一份提案针对一份整体画像或一款游戏个人记录；可包含多项局部操作，并携带 `proposal_id`、`base_revision`、`proposal_revision` 和证据引用。未来实现负责在同一事务中处理当前值、历史及提案状态，并遵守锁定、拒绝依据去重和撤销冲突规则。

本次宿主不补写上述行为。画像模块未接入时不能声称提案已送审、已自动保存或可撤销。未来接入后，回答状态和个人信息保存状态分别显示。

三个模块允许分别接入。画像仍不可用而某个 Agent 已接入时，Agent 可在明确的无画像状态下使用本轮输入和授权的游戏库资料；必须区分“暂不能读取画像”和“画像为空”。缺少关键个人背景时向用户澄清，不生成替代画像。

### 推荐 Agent

`RecommendationAgentPort.run(context, request)` 返回异步事件流。请求包括当前消息、消息窗口、已确认任务条件、动作和受控工具句柄。

| 字段 | 约束 |
| --- | --- |
| `scope` | `library_only` 或 `allow_outside`；默认仅库内 |
| `available_minutes` | 空值表示不限；有值必须是正整数 |
| `energy` 与 `experience` | 可选条件；原始文本和规范化条件保持可追溯 |
| `action` | `recommend`、`replace`、`compare`、`explain` 或 `feedback` |
| `shown_game_refs` | 本会话已经展示的候选；换一批时排除 |
| `feedback` | 当前排除、长期偏好意图或单款游戏反馈；长期写入交给画像接口 |

输出为 `clarification`、`answer` 或 `recommendation_batch`。新批次包含稳定批次编号、有序候选、理由、限制、拥有状态和来源。默认最多三款；不足时返回核实结果与限制说明。比较、解释和反馈不是新推荐批次。

宿主校验输出结构、游戏标识、库内候选归属及显式拥有状态，并拒绝库内模式中的库外条目。玩法适用性、事实依据和推荐理由质量由 Agent 实现验证，本次契约测试不能证明算法质量。

### 攻略 Agent

`GuideAgentPort.run(context, request)` 使用相同事件协议。请求包含明确游戏、问题、版本或模式、当前任务背景、帮助深度、剧透边界、尝试记录，以及 `ask`、`deepen`、`expand_existing` 或 `feedback` 动作。

`help_depth` 与 `spoiler_scope` 独立：要求更具体不自动扩大剧透范围。临时查询库外游戏可以通过会话引用明确的游戏身份，不需要将其伪装成已拥有游戏。

输出为澄清或回答，包含正文、来源、适用背景、当前帮助层级及可继续操作。`expand_existing` 可使用已生成且仍适用的内容；需要新生成时才再次执行 Agent。进度与目标变更只产生画像提案，不能直接改库条目。

### 受控工具和运行事件

| 工具 | 提供方 | 本次状态 |
| --- | --- | --- |
| `query_library` 与 `get_game_info` | 游戏库 | 实现本人查询、字段筛选和可用状态 |
| `query_personal_context` | 画像模块 | 接口预留 |
| `propose_personal_update` | 画像模块 | 接口预留，不能直写数据库 |
| `retrieve_game_evidence` | Agent 检索适配层 | 接口预留；本次不接 Tavily 或模型 |

Agent 内部事件至少声明 `status`、`clarification`、`result`、`personal_update_status` 和 `error`。宿主分配事件序号及请求编号；对外 SSE 的最终 `result` 只在业务提交成功后发出。首版只流式传输状态和完整结果，不把未经检查的模型 token 直接展示为可采信答案。

### 接入数据示例

推荐会话启动一轮请求时，前端只提交业务输入；用户身份和受控工具由后端补充：

```json
{
  "client_request_id": "90920543-a442-425a-8eb2-b29a4a253c9a",
  "message": "今晚想轻松探索，只有半小时",
  "action": "recommend",
  "conditions": {
    "scope": "library_only",
    "available_minutes": 30,
    "energy": "low",
    "experience": ["exploration"]
  },
  "replace_active": false
}
```

通过预检查后返回 `202`：

```json
{
  "request_id": "84510f49-589b-48dd-86a8-309503469fd0",
  "session_id": "530646f6-319b-4cba-8df1-476397e93aab",
  "status": "queued",
  "events_url": "/api/v1/requests/84510f49-589b-48dd-86a8-309503469fd0/events"
}
```

公共输出中，每个候选必须具有 `game_ref`、`rank`、`ownership`、`reason`、`limitations` 和 `evidence`。每个来源对象包含 `source_id`、`kind`、`url`、`excerpt`、`retrieved_at` 和 `applicability`；无来源时返回空集合并说明限制，不能编造 URL。结构字段齐全不表示事实已经验证，验证责任仍属于实际 Agent。

画像查询和提案共同使用以下条目契约：

| 类型 | 必需内容 |
| --- | --- |
| `PersonalItem` | `item_id`、`scope`、`category`、`value`、`revision`、`locked`、`sources`、`updated_at`；游戏范围还需 `library_entry_id` |
| `PersonalContextResult` | `availability`、`items`、`revision`；不可用时包含机器可读原因 |
| `ChangeProposal` | `proposal_id`、`target`、`base_revision`、`proposal_revision`、`operations`、`evidence_refs` |
| `ChangeOperation` | `operation_id`、`op`、`item_id` 或新条目临时标识、`before`、`after` |
| `ProposalOutcome` | `proposal_id`、`status`、`proposal_revision`、可选 `change_id` 和结构化冲突 |

`scope` 为 `global` 或 `game`；`op` 为 `add`、`replace` 或 `remove`。分类至少能表达偏好、习惯、状态、进度、目标和备注，具体类别字典由画像实现扩展并版本化。对同一操作编号重复处理必须返回已有结果。

画像输出状态声明 `pending_review`、`applied`、`rejected`、`conflict`、`manual_required`、`duplicate` 和 `not_implemented`。未实现属于能力结果，不得伪装为提案已经创建。

## 8 会话与请求执行

### 会话状态

推荐状态保存范围、时间、精力、体验、排除项和已展示候选。攻略状态保存游戏、版本、当前背景、提示深度、剧透边界、已展示内容及尝试。条件均按会话隔离；同一用户的建议队列跨推荐会话共享。

上下文最多包含最近 10 条用户和助手消息，含本轮用户消息且不重复拼接；系统提示与工具结果不计为这 10 条。早先确认的条件留在任务状态中。默认不把整个游戏库或所有个人记录发送给模型；个人资料经工具按需查询。

### 请求生命周期

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    queued --> cancelled
    queued --> superseded
    running --> succeeded
    running --> awaiting_input
    running --> failed
    running --> cancelled
    running --> superseded
    queued --> interrupted
    running --> interrupted
    succeeded --> [*]
    awaiting_input --> [*]
    failed --> [*]
    cancelled --> [*]
    superseded --> [*]
    interrupted --> [*]
```

`awaiting_input` 表示本轮已返回澄清问题；用户补充后创建新的请求，延续同一会话。`succeeded` 表示结果已提交，不等于画像修改已保存。

1. 校验主体、会话归属、AI 外发同意及对应 Agent 能力。未接入时直接返回 `501`，不创建看似正在执行的任务。
2. 根据 `client_request_id` 去重。相同编号和输入返回已有请求；同编号但输入不同返回 `409 IDEMPOTENCY_CONFLICT`。
3. 会话已有活动请求时默认返回冲突；显式 `replace_active=true` 才在事务中把旧请求设为 `superseded` 并启动新请求。
4. 宿主在事务外运行适配器；Agent 根据同一截止时间和预算约束执行工具调用。
5. 完成后再次检查请求、用户和会话状态；进行结构校验，并在短事务中保存正式结果及相关批次。
6. 前端仅接受当前活动请求的运行事件；迟到的旧结果不能覆盖新页面或更新队列。

关闭浏览器连接不等于取消。取消需要独立接口，先更新数据库状态，再通知执行任务停止；即使外部请求无法及时中止，其返回值也不能越过提交检查。

SSE 事件包含 `request_id`、单调递增的 `event_id` 和事件类型。重连通过 `Last-Event-ID` 尝试恢复；运行缓存不可恢复时改查请求状态。临时会话上下文已经失效则返回 `CONTEXT_EXPIRED`，不重新执行一个已成功的请求。

## 9 推荐批次与建议队列

推荐算法由预留模块提供，队列规则由本次业务后端实现。只有当前有效请求产生且成功提交的**新推荐批次**可以更新队列。

新队列由“新批次中按展示顺序去重的游戏”与“旧队列中未出现在新批次的游戏”拼接而成。例如旧队列为 A、B、C，新批次为 C、D，结果为 C、D、A、B。

提交时依次锁定请求和用户队列行，检查取消状态与批次唯一性，读取最新顺序并重排。调整位置时先删除该用户旧位置集合，再插入新位置集合，避免逐行交换违反位置唯一约束；全部修改在同一事务内完成。重复提交同一批次只返回原结果，不重排。

| 操作或状态 | 队列变化 |
| --- | --- |
| 成功的新推荐、成功的换一批 | 应用一次新顺序 |
| 比较、解释、反馈、查看攻略 | 不变 |
| 打开旧聊天、读取历史批次、SSE 重连 | 不变 |
| 无候选、澄清、失败、取消、被替代 | 不变 |
| 多会话同时成功 | 按实际提交顺序串行应用 |

队列可以包含身份明确的库外游戏，不会因此创建拥有关系。首页默认顺序先投影出队列内本人已拥有、未隐藏且未归档的游戏，再按名称和稳定 ID 展示其他符合条件的库条目。手动按名称或时长排序仅改变当前视图，不修改建议队列。

为避免用户正文已删除后留下可还原聊天的推荐理由，队列只保存游戏、位置、时间和批次引用。会话删除或保留期到期时清除批次正文与明细，仅在仍有队列引用时保留无正文的最小批次标识；解除全部引用后可一并清理。删除账户时这些记录全部进入清理范围。

## 10 前端页面与交互

前端保留阶段二原型的 Steam 风格游戏库布局。参考 HTML 内嵌截图作为视觉依据，不依赖上一级目录的独立原型文件。

| 页面 | 实现内容 | 未接入时的行为 |
| --- | --- | --- |
| 登录和注册 | 本地账号表单、校验和错误提示 | 与 Steam 关联分开 |
| 游戏库首页 | 封面网格、搜索筛选、建议排序、三行预览和展开 | 空库可直接补录或导入 |
| 游戏详情 | 名称、拥有状态、平台图片、累计时长、来源和攻略入口 | 个人记录区域显示模块未接入 |
| 添加与导入 | 手动补录、Steam 关联状态、导入进度、数量和重试 | 真实服务未配置时说明配置缺失 |
| 推荐聊天 | 范围和时间条件、消息列表、多会话、结果卡片与取消 | 会话可管理；生成入口提示 Agent 未接入 |
| 攻略聊天 | 游戏上下文、问题、帮助深度、剧透范围和来源区域 | 同上；不展示预设答案 |
| 个人中心 | 账户、Steam、AI 外发同意、保留设置、导出与删除 | 画像、审核、管理模式、历史只保留接入入口和不可用提示 |

首页固定保留“找一款游戏”和“添加游戏”两张入口卡片，均不参与数据排序或搜索。默认展示三行，行内卡片数随宽度调整；展开和搜索作用于全部符合条件的游戏。

推荐结果可携带游戏和必要背景进入独立攻略会话。点击这一入口不把临时条件写入画像，也不把游戏标记为已游玩。

页面区分加载中、空结果、未接入、配置缺失、网络失败和权限失效。操作失败保留尚未提交的输入；不能将失败响应转换为空列表。核心表单与操作支持键盘、可见焦点和文字状态，普通文本对比度目标至少 4.5:1。

## 11 账户安全与隐私

### 登录和访问控制

本地账户采用服务端会话，浏览器通过 `HttpOnly`、`SameSite=Lax` Cookie 携带随机凭证，生产环境启用 `Secure`。密码使用 Argon2 哈希，具体库及参数在实现时固定；密码哈希方式参考 [FastAPI 官方安全说明](https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/#password-hashing)。

写接口检查 CSRF Token 和允许的来源。登录后轮换会话凭证，退出和账户删除立即撤销会话。登录、注册和昂贵外部操作有频率限制。前端不保存 Steam API Key，不在 localStorage 存放登录凭证。

每次按当前主体过滤资源，并检查请求内关联的游戏、会话、批次和证据引用。对不可见资源统一返回 `404`，避免泄露其他用户是否拥有该记录。日志不记录密码、Cookie、API Key、完整 Steam 回调参数和聊天正文。

### 三类独立授权

- Steam 关联确认身份，读取范围仍受平台可见性限制。
- AI 外发同意控制是否可以向模型及检索服务发送本轮必要内容。
- 个人信息管理策略控制哪些修改手动处理、审核或自动应用，由预留画像模块实现。

任何一项授权不能替代另外两项。首次运行 Agent 前展示外发范围；未经同意，宿主不启动外部模型或搜索调用。

### 保留和删除

按 `ref` 内 SRS 的保留要求，默认不跨登录会话保存正文；用户可选择保存 30 天。实现采用以下明确规则：

| 数据 | 保存方式与清理 |
| --- | --- |
| 默认临时聊天 | 正文、任务条件和事件正文仅保存在进程内，并按用户和登录会话隔离；退出、过期或重启后失效 |
| 选择保存的聊天 | 正文、状态和来源必要片段持久化，统一设置 30 天到期时间；可提前删除 |
| 临时会话元数据 | 只保存运行编号、类型、状态和通用标题；不持久化从正文生成的摘要、标题或条件 |
| 访问与运行日志 | 保留 30 天；记录状态、耗时、计数和错误码，不记录敏感正文 |
| 游戏库与队列 | 保留至用户修改、归档或删除账户；保留必要的来源时间 |
| 个人画像与修改历史 | 由预留模块实现相同的导出、删除与生命周期契约 |
| 导出文件 | 仅本人可下载，短期有效，到期删除，不提供永久公开链接 |
| 账户删除 | 立即禁止新任务、撤销会话并使运行任务失效；在线个人数据 7 天内清除 |
| 备份 | 最长保留 30 天；恢复后先重放删除清单，再开放业务 |

退出会话后不可恢复默认临时聊天，因此不承诺临时会话的重启恢复。将临时聊天改为保存模式时，需要用户主动选择，并只保存仍存在的上下文。

会话删除立即使相关请求不可提交并清除正文、条件、结果和缓存。导出清单标明包含的数据域与未接入模块，不能声称导出了不存在的画像实现。未来启用画像模块时，其生命周期接口必须先通过验证；模块数据无法清理时，账户删除任务保持可重试状态，不报告完全清除。

## 12 配置与部署

预期工程结构如下，目录是后续编码安排，不表示已实现：

```text
code/
  ref/
  docs/
  frontend/
    src/app/
    src/features/
    src/api/
    src/components/
  backend/
    app/api/
    app/accounts/
    app/library/
    app/steam/
    app/conversations/
    app/tasks/
    app/recommendations/
    app/privacy/
    app/integrations/contracts/
    app/integrations/unimplemented/
    app/core/
    migrations/
    tests/
  deploy/
  compose.yaml
  .env.example
```

| 配置项 | 用途 |
| --- | --- |
| `APP_MODE` | 默认 `unified`；同一站点按账号选择模拟或真实 Steam，旧 real/demo 值仅兼容已有部署 |
| `PUBLIC_BASE_URL` | 规范站点地址，用于固定 OpenID 回调与来源校验 |
| `DATABASE_URL` | PostgreSQL 连接，仅后端使用 |
| `SESSION_SECRET` | 会话相关签名与校验用途的服务端密钥 |
| `STEAM_WEB_API_KEY` | 管理员配置的 Steam Web API Key |
| `STEAM_HTTP_TIMEOUT_SECONDS` | Steam 请求超时，初始可设 15 秒，有限重试共用导入截止时间 |
| `STEAM_IMPORT_DEADLINE_SECONDS` | 导入任务总时限，初始可设 60 秒，压测后调整 |
| `RECOMMENDATION_PROVIDER`、`GUIDE_PROVIDER`、`PROFILE_PROVIDER` | 首版默认 `unimplemented` |
| `CHAT_RETENTION_DAYS` | 保存模式正文保留天数，默认 30 |
| `LOG_RETENTION_DAYS`、`BACKUP_RETENTION_DAYS` | 日志与备份保留天数，默认 30 |

缺少 Steam Key 时，真实关联可独立验证，导入返回 `STEAM_NOT_CONFIGURED`；不能自动生成示例导入结果。正式配置需要管理员提供 Key 和可访问的规范回调地址，无须在设计阶段提交这些凭据。

目标部署运行 `web`、`api`、`db` 三个容器。Caddy 提供 HTTPS 和 `/api` 转发，数据库不对公网开放。数据库数据与证书数据持久化；迁移由发布步骤执行，不由每个请求触发。

提供存活和就绪检查、结构化日志、数据库日备份及恢复步骤。服务启动时处理遗留运行中任务；恢复演练目标为 RPO 24 小时、RTO 4 小时，达标情况以实际演练为准。

API 进程运行轻量维护循环，定期扫描到期数据和未完成的清理任务；启动时也执行补偿扫描。删除任务按操作编号幂等重试，直至完成或暴露可处理错误；不能因进程重启就把账户删除标记为已完成。导出文件使用受控持久目录，不进入公开静态文件目录。

## 13 验证与验收

本次验证重点是可独立交付的业务与模块边界。画像算法、推荐质量、攻略正确性和剧透控制只有接入真实模块后才能验收。

| 编号 | 场景 | 通过条件 |
| --- | --- | --- |
| V01 | 注册、登录、退出与跨用户访问 | 正常登录可用；退出立即失效；跨用户读取和关联全部拒绝 |
| V02 | Steam 回调 | 正常关联成功；伪造 SteamID、错误回调、过期状态和 nonce 重放均失败 |
| V03 | 真实公开游戏库导入 | 使用测试账户取得可见游戏并显示新增、更新、未变更、未解决与成功时间 |
| V04 | 私密、异常空、部分和超时响应 | 原库、用户展示覆盖和个人记录接口边界保持完整；错误可识别 |
| V05 | 重复及并发导入 | 不产生重复条目；解除关联后旧任务不提交 |
| V06 | 游戏库操作 | 补录、编辑、归档、搜索、筛选、排序和版本冲突正确 |
| V07 | 三个预留模块 | 能力状态准确；未接入返回 501；无假答案、假画像或假保存成功 |
| V08 | 消息窗口与会话隔离 | 最多 10 条消息，任务条件独立；攻略绑定正确游戏 |
| V09 | 取消、替代与重试 | 取消先成立时无结果写入；旧请求不覆盖新请求；同编号不重复执行 |
| V10 | 推荐队列 | A B C 加 C D 得到 C D A B；批次只应用一次；并发按提交顺序处理 |
| V11 | 首页和详情 | 两个入口固定；默认三行；搜索覆盖全库；个人信息区域明确显示接入状态 |
| V12 | 保留、导出和删除 | 临时正文不进入持久库；保存数据按期清理；账户删除后任务失效且恢复不复活 |
| V13 | 示例与真实环境 | 数据隔离、标识持续可见；真实接口故障不会返回示例结果 |
| V14 | 部署与恢复 | 干净环境启动、迁移、重启、备份恢复及删除清单重放可执行 |

核心业务用不调用真实外部服务的自动化测试覆盖，Steam 适配器另做小规模真实集成验证。请求竞态、队列幂等及数据库约束在 PostgreSQL 上验证，不用 SQLite 结果替代。

普通读写沿用受控环境下 50 并发用户、每用户 1000 条库记录、p95 不超过 2 秒的测试基线。包含模型调用的推荐与攻略延迟、费用和来源质量属于后续 Agent 接入验收，不能用接口替身的速度宣称达标。原 SRS 的攻略 p95 20 秒、30 秒超时和调用费用指标保留为后续核验基线，按阶段二要求重新测量。

## 14 实施顺序与交付

| 步骤 | 交付内容 | 完成依据 |
| --- | --- | --- |
| 1 | 工程结构、配置、API 约定、数据库迁移、三个预留模块契约 | 基础启动成功；OpenAPI 和类型一致；未接入状态可验证 |
| 2 | 账户、归属校验、游戏库和平台资料 | 手工建库、持久保存、归档和搜索可演示 |
| 3 | Steam 关联、真实导入和独立示例模式 | 真实测试账户导入通过；失败与重复场景通过 |
| 4 | 会话、任务运行宿主、取消、批次和队列 | 借助测试适配器验证宿主业务；生产仍明确显示模块未接入 |
| 5 | 前端组件化及接口联调 | 核心页面对接真实业务，预留模块入口状态正确 |
| 6 | 导出删除、部署、备份恢复和说明 | 关键验收通过；交付启动文档、配置样例、测试与恢复记录 |

后续编码交付包含前后端源码、数据库迁移、接口文档、三模块契约、部署配置、环境样例和关键测试。真实 Agent 的提示词、模型密钥、检索链路及画像业务实现不在本次交付中。

当前范围与架构已具备开始编码所需的信息。真实 Steam 联调时再配置项目 Key、规范回调地址和测试账户；这些运行参数不阻塞本设计。
