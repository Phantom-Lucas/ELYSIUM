# ELYSIUM

个人游戏库应用，支持 Steam 导入、游戏资料管理和个人游玩记录。

## 项目启动

安装 Docker 和 Docker Compose，在项目根目录执行：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，将 `SESSION_SECRET` 和 `POSTGRES_PASSWORD` 改为各自独立的随机值（至少 32 位，使用字母、数字、`-`、`_`），然后启动：

```powershell
docker compose up -d --build
```

访问 [http://localhost:8080](http://localhost:8080)，可体验示例游戏库或注册个人账户。首次启动自动迁移数据库并创建公开示例数据；真实 Steam 导入需在网页配置个人 Key 或在 `.env` 配置站点 `STEAM_WEB_API_KEY`，关联 Steam 后选择游戏导入。

## 库内推荐

在项目根目录的 `.env` 填写 `RECOMMENDATION_MODEL_BASE_URL`、`RECOMMENDATION_MODEL_API_KEY`、`RECOMMENDATION_MODEL` 和 `TAVILY_API_KEY`。模型地址填写提供方的 OpenAI 兼容基础地址，应用会追加 `/chat/completions`。模型须支持 JSON 输出。可用同一组体验用例分别切换千问和 DeepSeek，比较条件解析、依据质量和用时。

重建或重启容器后，在游戏库打开「游戏库分析」并完成 AI 授权，即可启动后台分析。打开「找一款游戏」可以发起库内推荐、查看检索进度和引用。推荐会按需触发缺失或过期分析的刷新。分析周期由 `LIBRARY_ANALYSIS_REFRESH_DAYS` 控制，默认 7 天。

停止服务：`docker compose down`，数据保留在 Docker 卷中。

## 完善游戏信息

真实 Steam 游戏入库后，后台会按 AppID 补充商店简介、官方类型和玩法标签。游戏库中的「完善游戏信息」可补齐已入库的游戏，也可重试缺失的字段。配置模型和 Tavily 并开启 AI 授权后，点击按钮可以用公开资料补充商店缺少的简介或标签。

详情页提供资料来源。补充标签会用于推荐初筛和游戏库分析，个人手写标签和说明可以继续单独编辑。

## 游戏攻略

攻略和推荐共用上述模型及 Tavily 配置。完成 AI 授权后，从游戏详情或推荐卡片点「查询攻略」，选择帮助程度和剧透范围。可以填写版本与当前背景，按需勾选使用该游戏的个人记录。攻略会展示查证进度，并逐条给出建议与来源。

「再具体一点」会沿用剧透范围并加深一层。「我试过了，仍然无效」会用已有尝试作为背景核查其他办法。版本、阶段或来源不足时，攻略会追问或说明缺口。

## Agent 对照验证

`AGENT_ENGINE=langchain` 是默认的推荐和攻略引擎，所用模型需要支持 Tool Calls 与 JSON 输出。`AGENT_ENGINE=workflow` 可用于对照。新引擎按回合载入已授权的画像。推荐会结合完整的库内候选与查证资料，攻略会按问题拆分主题。两者在返回前核对事实与证据。语义提取的画像项保留玩家原话，经审核后才进入已确认画像。

在已安装后端依赖的 Python 环境中，从项目根目录运行以下命令。脚本使用公开游戏样例，首次保存搜索资料，后续复跑复用同一份资料。各方案都会调用配置的模型 API。

```powershell
python scripts/compare_agents.py --snapshot backend/.venv/agent-search-snapshot.json --compare-model deepseek-v4-pro
```

用固定公开资料运行验收题。加 `--live` 可抽查实时 Tavily 检索。

```powershell
python scripts/evaluate_game_assistant.py --snapshot backend/.venv/native-agent-snapshot.json
```

## 玩家画像

在推荐或攻略页打开「画像设置」，可以选择自己管理、审核后更新、AI 管理，或按类别分别授权。第一次体验可选「审核后更新」。在推荐中输入「我一直不喜欢回合制，给我推荐一款游戏」，回复会带上修改建议。核对原话并接受后，后续推荐会降低回合制候选的优先级。当次输入的玩法和时间条件优先，平时的单次游玩时长只在时长有依据时参与排序。

攻略中勾选「使用这款游戏的已有个人记录」，再输入「我已经击败毁灭者了，接下来怎么准备？」。攻略可立即用明确的进度回答，并按策略提出或保存该游戏的进度更新。下次开启记录读取时可接着上次进度问。审核页可检查原值、新值和原话，修改记录中可撤销已保存的改动。临时偏好和假设不进入画像。

对话中的画像维护先识别长期信息或明确的移除要求，再查询对应类别的已有记录。重复信息无需保存。说「请忘掉我喜欢卡牌这条记录」可提出移除建议，审核页会展示被移除的原值；接受后可在修改记录中撤销。仅手动管理、锁定条目或无法唯一匹配时不会进行自动覆盖。

整体画像可维护玩法偏好、单次游玩习惯、游玩频率。游戏详情可维护状态、章节、进度、目标、版本、模式和玩法倾向。两处都可在添加记录时选择「自由条目」，补充预设字段没有覆盖的长期约束。整体最多 5 条，每款游戏最多 3 条。旧的自定义类别仍可查看和编辑。

推荐和攻略的 LangChain Agent 会按当前问题查找相关自由条目。对话中识别到新的长期约束时，可以建议合并同主题条目。名额已满时，有明确依据才会提出替换建议，所有自由条目的 AI 变更都需要审核后才会保存。

## 接口文档

- [接口说明](docs/接口文档.md)：调用方式、实现状态和模块接入。
- [字段参考](docs/接口字段参考.md) · [OpenAPI 文件](docs/openapi.json)。
- 启动后访问 [Swagger](http://localhost:8080/api/v1/docs)，API 前缀为 `/api/v1`。

## 功能状态

已实现：

- 注册、登录、示例体验及账户间数据隔离。
- 游戏库搜索、手动补录、资料编辑、图片上传、隐藏与永久出库。
- Steam 身份关联、个人 Key 管理、选择性导入游戏库与游玩时长。
- 整体偏好和习惯、单款游戏状态、章节、进度、目标和玩法倾向。支持会话提案、按类别管理、锁定、审核和撤销。
- 多会话、任务状态、SSE、取消和建议队列宿主；数据导出与账户删除。
- 按用户保存的整库分析，以及 LangGraph 库内推荐。模型和 Tavily 配置好后可通过推荐聊天使用。
- LangGraph 游戏攻略，支持版本核对、分层提示、个人记录授权及逐条来源。

未实现或未完成：

- 库外推荐属于后续功能。
- 归档、Steam AppID 绑定、聊天保留设置及 Steam 解除关联已有后端接口，网页入口尚未完整提供。

## 项目架构

浏览器 → Caddy（静态页面与 API 代理）→ FastAPI → PostgreSQL。

```text
frontend/   React + TypeScript + Vite，页面与接口调用
backend/    FastAPI + SQLAlchemy，业务服务、模块协议及 Alembic 迁移
deploy/     Caddy、Docker 构建与备份脚本
docs/       接口说明、字段参考及 OpenAPI
scripts/    环境配置、接口生成与维护脚本
compose.yaml  数据库、迁移、API 与网页服务编排
```

个人记录默认持久化到 PostgreSQL；推荐与攻略通过 `backend/app/integrations/contracts.py` 的协议接入。运行所需的生成模板、样式、示例数据和接口类型已纳入源码，构建无需本地 `ref/`。
