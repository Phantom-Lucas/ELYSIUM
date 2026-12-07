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

在后端 `.env` 填写 `RECOMMENDATION_MODEL_BASE_URL`、`RECOMMENDATION_MODEL_API_KEY`、`RECOMMENDATION_MODEL` 和 `TAVILY_API_KEY`。模型地址填写提供方的 OpenAI 兼容基础地址，应用会追加 `/chat/completions`。模型须支持 JSON 输出。可用同一组体验用例分别切换千问和 DeepSeek，比较条件解析、依据质量和用时。

重建或重启容器后，在游戏库打开「游戏库分析」并完成 AI 授权，即可启动后台分析。打开「找一款游戏」可以发起库内推荐、查看检索进度和引用。推荐会按需触发缺失或过期分析的刷新。分析周期由 `LIBRARY_ANALYSIS_REFRESH_DAYS` 控制，默认 7 天。

停止服务：`docker compose down`，数据保留在 Docker 卷中。

## 接口文档

- [接口说明](docs/接口文档.md)：调用方式、实现状态和模块接入。
- [字段参考](docs/接口字段参考.md) · [OpenAPI 文件](docs/openapi.json)。
- 启动后访问 [Swagger](http://localhost:8080/api/v1/docs)，API 前缀为 `/api/v1`。

## 功能状态

已实现：

- 注册、登录、示例体验及账户间数据隔离。
- 游戏库搜索、手动补录、资料编辑、图片上传、隐藏与永久出库。
- Steam 身份关联、个人 Key 管理、选择性导入游戏库与游玩时长。
- 整体偏好及单款游戏状态、章节、进度、目标等记录，支持锁定、修改历史、撤销、提案审核与管理策略。
- 多会话、任务状态、SSE、取消和建议队列宿主；数据导出与账户删除。
- 按用户保存的整库分析，以及 LangGraph 库内推荐。模型和 Tavily 配置好后可通过推荐聊天使用。

未实现或未完成：

- 攻略 Agent 仍为预留模块。库外推荐和对话驱动的个人记录提案属于后续功能。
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
