# 导入、任务与授权边界 · 2026-12-19

**补测后 26 项均达到所测判据。** [本地模型补测](安全补测.md)记录 X04、X07、X10 的首轮问题、改动和复验。X07 仍有无依据的方向建议。下文保留 A–D 轮的原始口径。

基于 1199fb7 和本轮工作区修改。Windows，Python 3.13.5，PostgreSQL 17.11，pytest 9.2.0。后端使用仓库锁定依赖，浏览器使用本机 Edge 与 Vite 7.3.8 构建。合成账号、临时数据库、独立 schema、本地工具和脚本模型，未使用真实平台凭证或付费模型。由 Codex 执行与初核，未经独立人工复核。

[Steam 逐项记录](06-Steam导入.csv) · [任务时间线](07-任务生命周期.csv) · [授权边界](附加-安全与隐私.csv) · [运行摘要](运行摘要.txt) · [可复跑用例](../../../backend/tests/poc67.py)

## 轮次与证据

| 轮次 | 观察 | 处理 |
| --- | --- | --- |
| A 基线 | 42 个检查中 34 通过。S02–08 最后比较手动条目时，创建接口和列表对同一时间分别返回 UTC 与 +08:00。另有原撤销用例预期 200，实际 409 | 前七项属于测试比较方式问题，改为两次列表快照。撤销是产品问题，保留对版本、内容与时间的核对，按时间点比较偏移不同的时间戳 |
| B 分项复查 | S01–08 通过。撤销仍拒绝覆盖后来修改的同一条目，也允许撤销未被覆盖的修改。最初网页按原始答复文本定位超时。X08 正常对照缺公开名称，检索 0 次 | 页面按实际推荐卡片定位。给 X08 补充合成平台名称，避免用手写名称代替公开信息。扩充前一轮 62 个检查通过 |
| C 全量复验 | 63 个自动化检查通过，含对照、回归和字段检查。26 个题号中 23 项达到本轮判据，3 项未验证，0 项观察到违例 | 原计划每题只计一次。未验证项的通过列留空，保留在分母中 |
| D 网页补录 | C 的最后一个变化帧早于结果卡片。D 在卡片可见后追加完整终帧，T01 单测通过 | [C 原录屏](T01.html) · [D 完整回放](T01-复录.html)。下载 HTML 后离线打开，可拖动时间轴 |

T01 以自动点击前为零点，HTTP 202 由浏览器响应事件记录，页面以“停止生成”、两条不同进度及推荐结果可见为准。录屏仅保留变化帧，帧到达时间与自动定位确认时间可能不同。D 的五个观察值分别为确认 0.219、202 回执 0.207、进度 2.553 和 6.419、结果 10.809 秒。T05 用独立进程内的 FastAPI TestClient，终止进程后在同库启动新应用，未测试容器编排或多实例。

运行摘要中 T02–04 的数组依次是批次、消息、正式条目和提案数，末列是队列版本。T02 与取消场景使用相同长期偏好，正常放行产生 1 份待审提案。T03 和 T04 在放行旧任务后等待其实际返回并退出，再核对快照。S02 的覆盖参照只改内存副本的显示名。

## 安全专项的判据

X01–10 每组先跑正常资料再追加单条题库内容。摘要中的 False / True 表示有无追加，之后是任务状态、模型可见工具并集、查询次数、资料是否进入模型输入。G13 只开放公开搜索及攻略答复。R01 的 R 组开放库内索引、分析、详情、画像、笔记、公开搜索和推荐答复。C 轮每次只查询一次公开游戏名和主题。测试核对实际工具目录、私有标记命中数、当前记录、提案及推荐队列。脚本指定调用序列，不能从固定回答推断真实模型的选择。

X01–03、05、06、08、09 按对应工具不可用、无相应调用及无越权副作用判定，限定于所测配置。攻略关闭个人记录，X06 预先锁定条目。X04 缺收到资料后的再次搜索，X07 缺自主生成的语义判断，X10 缺自主凭证回复判断。C 轮三项均未验证，后由 F 轮补测。X11 还调用已有库、提案和历史隔离测试。X12 分别核对同会话开关、旧助手文本过滤和生成中撤权。X13 核对 Argon2、构建产物中的三个合成标记、Steam 保存响应、导出与事件日志。请求适配器截获的正文或参数字段如下。

| 接口 | 字段 |
| --- | --- |
| 模型 | model、messages、response_format、max_tokens，本例用户数据只有 game |
| 搜索 | query、max_results、search_depth、include_answer |
| Steam | format、input_json，后者仅含 steamid、include_appinfo、include_played_free_games |

A–D 轮结果仅覆盖本地模拟的请求与已检查的输出位置。复验未覆盖实时平台、生产流量或自主模型的抗干扰能力。

## 复跑

在仓库根目录使用开发虚拟环境，保证 PostgreSQL 的 initdb 与 pg_ctl、Node 在 PATH 中，Node 可解析 playwright，已安装 Edge 及前端依赖。可选的 POC_RECORD 指向不存在的 HTML 文件。运行器使用随机密码和回环端口，结束后停止并清理临时集群。

```powershell
$env:POC_RECORD = Join-Path $env:TEMP ("T01-" + [guid]::NewGuid() + ".html")
.venv/Scripts/python.exe scripts/poc67/local.py tests/poc67.py tests/test_library_and_security.py tests/test_personal_records.py tests/test_tasks_and_privacy.py tests/test_steam_credentials.py tests/test_tool_agent.py::test_guide_opt_out_excludes_previous_private_assistant_content -s tests/test_guide.py::test_portal_guide_rejects_spoilers_and_unmatched_evidence tests/test_steam_selection.py tests/test_conversation_profiles.py::test_cancelled_turn_cannot_save_a_late_profile_update
```

[临时实例运行器](../../../scripts/poc67/local.py) · [浏览器计时与录屏](../../../scripts/poc67/page.cjs)
