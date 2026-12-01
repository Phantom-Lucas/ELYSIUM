# ELYSIUM

ELYSIUM 是个人游戏库与 Steam 接入应用。同一个网站提供示例体验、个人账号、手动建库、真实 Steam 身份关联与导入、个人游戏记录、整体偏好、多会话、任务运行宿主、建议队列、导出与删除。推荐 Agent、攻略 Agent 仍提供接口与接入入口。

## 快速运行

推荐使用 Docker Compose。需要 Docker Engine 与 Compose 插件；初次构建需要联网下载镜像与依赖。

1. 将 `.env.example` 复制为 `.env`。
2. 将 `SESSION_SECRET` 和 `POSTGRES_PASSWORD` 替换为随机值。数据库密码使用 URL 安全字符；例如 `python -c "import secrets; print(secrets.token_urlsafe(32))"`。
3. 保持 `APP_MODE=unified`，执行：

   ```powershell
   docker compose up --build
   ```

4. 打开唯一入口 [http://localhost:8080](http://localhost:8080)。点击“直接体验示例游戏库”进入模拟账号；注册或登录自己的账号后即可使用真实 Steam。退出后回到同一登录页切换账号。共享示例账户不能删除。

Compose 会先等待 PostgreSQL 就绪，执行 Alembic 迁移，再启动 API 和网页。数据库不暴露公网端口。使用 `docker compose down` 停止服务；保留数据卷即可保留游戏库。不要用 `down -v` 作为日常停止方式。

## 在网页配置和导入 Steam

示例和个人账号共用同一网址、同一 API，由不可通过请求修改的账户标识决定使用模拟或真实 Steam 适配器，业务数据始终按 user_id 隔离。新注册账号全部为个人账号，不会因站点支持示例而调用模拟导入。

普通用户配置 Key 无需运行命令或修改 `.env`：

1. 打开 [ELYSIUM](http://localhost:8080)，注册或登录自己的账户，点击“导入或补录游戏 → 从 Steam 导入”。如果当前是示例账号，先点击“退出登录”。
2. 页面显示 Key 配置状态。如果站点已经提供 Key，可以直接关联并导入。否则点击“前往 Steam 官方申请 Key”，按 Steam 页面提示登录、登记域名并确认条款。本机开发域名可先尝试 `localhost`，以官方表单校验为准。
3. 将申请到的 Key 粘贴到页面密码框，点击“保存 Key”。立即生效，无需重启；可以在同处更换或清除自己的 Key。保存只检查格式，有效性在实际导入时由 Steam 验证，错误会显示在导入页。
4. 点击“关联 Steam 账号”，在 Steam 官方页面确认身份；返回后点击“导入 Steam 游戏库”读取待选列表。游戏资料需要允许服务器访问。
5. 在“选择要导入的游戏”里搜索并勾选，支持全选筛选结果、只选未入库游戏、取消全部。默认不勾选；确认按钮显示所选数量。点击“确认导入”后才写入游戏库，未勾选的游戏不导入。列表失效时重新读取。

个人 Key 只用于当前账户，后端加密入库，不向浏览器回显原文，也不写入浏览器存储、日志或数据导出。未保存个人 Key 时使用站点的 `STEAM_WEB_API_KEY` 配置；清除个人 Key 不影响游戏库或站点配置。更换或清除 Key 会取消本人在途导入，随后可重新导入。加密密钥由部署时的 `SESSION_SECRET` 派生，备份恢复时须保留该秘密；更换它后用户需要重新填写 Key。

部署者初始化新机器可使用 `configure_steam.py --prepare-only` 生成统一的 `.env`，再执行 `docker compose up --detach --build --wait`。服务器统一 Key 仍可选用该脚本隐藏输入；普通用户在页面保存个人 Key 即可。旧 `scripts/start-real.ps1` 已改为启动同一个网站，不再创建第二个环境。

已有安装升级时保留原 Compose 项目名、数据库名和数据卷，设置 `APP_MODE=unified` 并执行迁移。0003 迁移标记原共享示例账号，保留原个人账号及所有库记录，解除个人账号遗留的模拟 Steam 关联，随后即可关联真实 Steam。全新部署直接创建空库并迁移到最新版本。

Steam 官方 OpenID 回调由后端验证签名、身份发现、回调地址、一次性状态和 nonce，成功后自动回到导入页。ELYSIUM 不收集 Steam 密码，Key 仅用于服务器向 Steam 发起 HTTPS 请求，使用 `x-webapi-key` 请求头，不出现在请求 URL 或前端响应中。

关联只确认身份，导入受游戏资料可见性影响。公开游戏库可读取实际返回的名称、图片引用与累计时长。私密、超时或不完整响应不覆盖旧库；稳定 AppID 用于合并，不按名称自动合并。补录的个人展示名、隐藏和归档设置会保留。尚无任何可用 Key 时可以先关联身份，但需要在页面配置 Key 才能导入。

正式域名部署时设置规范的 `PUBLIC_BASE_URL`、`SITE_ADDRESS`，启用 `SECURE_COOKIES=true`，并将公网 80、443 映射到 Caddy。回调地址固定为站点地址加 `/api/v1/integrations/steam/callback`。浏览器访问地址与 `PUBLIC_BASE_URL` 必须一致，否则写入请求会被来源校验拒绝。

## 本地开发

需要 Python 3.12 以上、Node.js 22.12 以上或 Node.js 24，以及 PostgreSQL 17。以下命令从项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.lock -e "./backend[dev]"
```

在 `.env` 中为本地 PostgreSQL 设置 `DATABASE_URL`，配置随机 `SESSION_SECRET`，将 `PUBLIC_BASE_URL` 设为 `http://localhost:5173`。然后执行：

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

另一个终端执行：

```powershell
cd frontend
npm ci
npm run dev
```

Vite 将 `/api` 转发到本地 API。如需只用一个端口运行构建后的页面，先执行 `npm run build`，再在根目录启动 API 时配置 `SERVE_FRONTEND=true`，并将 `PUBLIC_BASE_URL` 改为 `http://localhost:8000`。生产环境仍由 Caddy 提供静态文件。

中文说明见 [接口文档](docs/接口文档.md) 与 [接口字段参考](docs/接口字段参考.md)。在线 Swagger 位于 [http://localhost:8080/api/v1/docs](http://localhost:8080/api/v1/docs)，OpenAPI 位于 `/api/v1/openapi.json`，接口前缀为 `/api/v1`。写入请求先通过 `/auth/csrf` 获取 Token，再通过 `X-CSRF-Token` 请求头携带；浏览器客户端已经处理这一过程。

## 模块接入

接口位于 [contracts.py](backend/app/integrations/contracts.py)，输入输出模型位于 [schemas.py](backend/app/schemas.py)。前端契约位于 [contracts.ts](frontend/src/api/contracts.ts)。

- `PersonalInfoPort`：整体画像、单款个人记录、修改提案、审核、策略、历史、撤销及导出删除生命周期。
- `RecommendationAgentPort`：接收当前条件和会话上下文，产生受约束的推荐事件与最终结果。
- `GuideAgentPort`：接收游戏、问题、背景、帮助深度及剧透范围，产生回答事件。

个人记录默认由 `StoredPersonalInfo` 保存到 PostgreSQL，迁移版本为 0005。详情页可记录状态、章节、进度和目标，也可自定义类别；整体画像可保存跨游戏偏好。条目支持编辑、移除、锁定、更新时间、修改历史和冲突检查后的撤销，Steam 导入不会覆盖这些数据。默认管理策略为手动；有依据的提案可按用户授权走审核或自动更新，提案校验与正式修改、历史在同一事务中处理。没有接入 Agent 时不会自行生成提案或推断进度。

通过 `create_app(providers=Providers(...))` 可替换个人记录提供方或接入 Agent。推荐和攻略默认仍为 `available=False`，生成请求返回 `501 MODULE_NOT_IMPLEMENTED`；仓库没有模型调用、提示词或 LangGraph 工作流，测试替身不在运行环境自动启用。显式注入 `UnimplementedPersonalInfo()` 可测试个人记录模块未接入时的行为。

Agent 只能使用 `ExecutionContext.tools` 访问本人资料，不接收数据库连接。结果提交由宿主处理：取消或被替代的请求不能提交结果，新推荐批次与队列在同一事务中保存。同一批次只应用一次；比较、解释和打开旧聊天不改变队列。

`game_ref` 是后端稳定 UUID，SteamID 使用字符串。拥有状态、隐藏和归档属于游戏库；进度、目标、状态、偏好及个人备注由个人记录服务保存，与平台事实分开。现有安装升级时先备份，再运行 `alembic -c backend/alembic.ini upgrade head`；迁移只增加个人记录表，不把原稿示例进度写入真实账户。

## 测试与接口同步

后端事务测试要求隔离的 PostgreSQL 测试数据库。每个测试创建独立 schema 并在结束后清理，不以 SQLite 代替事务验证：

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://elysium:你的密码@127.0.0.1:5432/elysium_test'
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

前端使用 jsdom 测试搜索、手动添加及 Agent 未接入行为：

```powershell
cd frontend
npm test
npm run build
```

已运行的示例环境可以进行 HTTP 联调：

```powershell
.\.venv\Scripts\python.exe scripts/smoke_http.py --base-url http://localhost:8000
```

该脚本只接受明确标记为示例模式的环境，会创建并归档一条测试游戏，验证失败导入保留旧库，并清理测试会话。

更新接口后从根目录导出 OpenAPI，再更新前端生成类型：

```powershell
.\.venv\Scripts\python.exe scripts/export_openapi.py
.\.venv\Scripts\python.exe scripts/export_api_reference.py
cd frontend
npm run types:api
```

## 隐私与恢复

默认临时聊天的正文和条件只在内存中，退出、过期或服务重启后失效。用户可主动保存 30 天。密码使用 Argon2 哈希，登录使用服务端 Cookie，会话凭证只以摘要入库。模型和搜索未接入时不会发生 AI 外发。

导出文件通过本人鉴权下载，一小时过期，包括已保存的个人记录、修改历史、策略和提案。账户删除需要再次输入密码；提交后立即撤销登录态并停止任务。清理任务可幂等重试，个人记录随账户清除，单款记录及其历史随游戏出库清除。队列只保留必要排序关系，不在聊天正文到期后继续保存推荐理由。

删除请求还写入独立运行卷中的 `deletions.jsonl`，以防恢复旧数据库时重新出现已删除账户。这个卷与数据库备份分开保留，文件包含最小主体标识和操作编号，不包含聊天正文。恢复时必须先提供最新删除清单，再启动 API。不能把旧数据库和同一时点的旧清单一起当作“最新清单”恢复。

运行日备份可使用 [backup.sh](deploy/backup.sh)。生产环境需将备份加密存放到异机，并为独立删除清单配置持续保存或同步；恢复点目标 24 小时、恢复时间目标 4 小时需在实际部署中演练。最迟 30 天淘汰备份与过期删除标记。API 不启用可能含 Steam 回调查询参数的访问日志，维护错误仅记录错误码。

## 参考与交付边界

- [首版实现设计](docs/ELYSIUM_首版实现设计.md)
- 界面原稿和课程参考材料位于本地 `ref/`，整个目录不随公开源码发布。
- [OpenAPI](docs/openapi.json)
- [Steam 身份验证](https://partner.steamgames.com/doc/features/auth?l=english)
- [Steam Web API](https://partner.steamgames.com/doc/webapi_overview)

真实 Steam 网络适配器已实现，并使用模拟上游响应验证；真实账户授权与导入仍需实际 Key 和账户完成外部验收。Docker 镜像已构建并在本机启动验证；正式环境 HTTPS、异机恢复和性能仍需验收。浏览器工具当前不可用，已完成的前端验证为 TypeScript 检查、生产构建和 DOM 交互测试。

## 界面原稿同步

界面以本地 `ref/ELYSIUM.html` 为视图基准，直接保留原稿的页面模板、CSS、封面和响应式列数算法。`frontend/src/reference/view.js` 是生成的纯展示模板；`controller.ts` 连接真实登录、游戏库和 Steam 接口。生成的视图、样式和示例数据已纳入源码，正常构建、运行无需 `ref/`。如需从原稿重新生成，先在本地放置 `ref/ELYSIUM.html`，再运行 `python scripts/sync_reference_ui.py`，不应手动改写生成模板。原稿一致性测试在缺少本地原稿时自动跳过，其余测试照常运行。

共享示例账户的初始游戏库与原稿一致：24 款已拥有、4 款库外示例。个人记录和整体偏好读取数据库中的实际条目，初次无记录时显示为空；原稿静态画像与提案不自动写入数据库。保存、锁定、接受及撤销逐项调用对应接口，失败保留输入。前端不伪造 Agent 回答。详情页现可上传封面与背景图（PNG/JPEG/WebP，最多 5 MiB），选择文件后显示文件名，点击“上传图片”保存；失败可直接重试。点击“游戏出库”并二次确认后永久删除库条目及关联记录，不提供回收或恢复入口。时长统一最多显示一位小数。

依据参考需求补充的入口：游戏详情可“隐藏游戏”或“取消隐藏”，隐藏后资料保留且默认不参与库内推荐，在游戏库勾选“显示隐藏游戏”可以找回。个人中心 → 管理设置 → 隐私与账户数据，可以导出本人数据，任务完成后下载文件；删除账户需要输入当前密码并明确勾选确认，受理后返回登录页显示清理状态，也可手动刷新。共享示例账户不可删除。密码与删除状态凭证不写入浏览器存储；关闭或刷新网页后，页面不再保留本次删除状态凭证，后台删除仍会继续。参考需求未定义独立的归档游戏操作，本轮不新增该入口。

## 公开源码与数据库初始化

公开源码只提供 `.env.example`、数据库结构迁移和公开示例游戏数据，不包含任何真实账户、Steam 凭据、个人记录、聊天或数据库转储。首次启动执行 0001～0005 迁移；unified 模式创建共享示例账户和 28 款公开样本（24 款已拥有、4 款库外示例），个人记录、个人 Key、聊天和导出均为空。real 模式不创建示例账户。

本地 `.env`、`.tools`、`runtime`、整个 `ref/`、备份、日志、构建产物、测试缓存、依赖目录和编辑器本地配置均已排除 Git。`ref/` 中包括 `ELYSIUM.html` 在内的所有参考材料只保留在本地，不进入源码包。每次在新机器部署都要独立生成 SESSION_SECRET 和数据库密码，不要复制其他机器的本地配置。

提交前检查和打包（从项目根目录运行）：

```powershell
git add .
python scripts/prepare_release.py --check-only
python scripts/prepare_release.py
git diff --cached --stat
```

脚本检查 Git 暂存的实际文件，拒绝敏感目录、备份、私钥、常见服务凭据、个人机器路径，以及本地配置中的密钥出现在源码中。生成的 `release/ELYSIUM-source.zip` 和 SHA-256 文件只含通过检查的公开源码；release 目录自身不提交。脚本检查不能替代人工审阅。请在确认自己的 Git 作者信息和目标仓库后再提交、推送；准备源码不会自动创建或上传远程仓库。
