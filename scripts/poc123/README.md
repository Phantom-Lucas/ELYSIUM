# 阶段三实验 1–3 · 本轮工具

## 12 月 18 日 · 实验三修正后工作流 F

[四版原答](../../docs/PoC实验设计/四版本对照-20261218/原答对读.html) · [四版分析](../../docs/PoC实验设计/四版本对照-20261218/README.md) · [读感与实用性口径](../../docs/PoC实验设计/四版本对照-20261218/评阅口径.md)

离线复算在根目录运行 `py -3 scripts/poc123/workflow4_report.py`。只使用标准库和已发布记录，验证四组题面、画像、原答哈希、费用、评阅映射和历史得分，重建 CSV 与 HTML。双人评阅意见和导出的偏好应另存。源码指纹按实际运行时的文件字节计算，跨机复制时保留原始编码和换行。[输出修正差异](../../docs/PoC实验设计/四版本对照-20261218/输出修正.patch)方向为实验版 E 到 F。

本次实际运行沿用下文的环境、前端构建和累计上限。[workflow4.py](workflow4.py) 复用 E 批次输入校验。无参数只核对输入，`--replay` 和 `--web` 会调用付费服务，F 记录在 `runtime/poc123/workflow4-20261218`，已有记录不覆盖。L02 仍通过 Agent。网页采集器沿用 N 标签，发布时把本批三条工作流记录标为 F 以区分版本。独立新实验需另设目录和台账标签。

[workflow4_data.py](workflow4_data.py) 传入 `1 24` 可在本机回合文件齐全时打印去标签的固定题正文。混排采用记录号加固定前缀的 SHA-256 排序，位置为 A–D。传 `--freeze` 只用于本批本地回合与账本齐全时导出脱敏件。[workflow4_review.py](workflow4_review.py) 保存每项判据、实用性和读感初评，前两位分别是实用性和读感分。没有用其他批次的判断代替新回答评阅。

## 12 月 18 日 · 实验三新版工作流

[汇总分析](../../docs/PoC实验设计/三架构对照-20261218/README.md) · [三栏对读页](../../docs/PoC实验设计/三架构对照-20261218/原答对读.html) · [三组配对](../../docs/PoC实验设计/三架构对照-20261218/同题配对.csv)

在项目根目录运行以下命令可离线重建对读页及统计表。只需 Python 标准库，不调用外部服务。脚本校验题面、分数、批次哈希、调用编号、计价和主要分母。手工评语另存，重建会覆盖同名生成件。页面匿名模式的偏好只在当前页面保存，点“导出我的偏好”可另存 CSV。

~~~powershell
py -3 scripts/poc123/workflow3_report.py
~~~

E 批次只新跑 N。原 W/T 均取 C 完整复测，网页三列按历史批次展示。E301–E324 为固定题，E3L01–E3L04 为网页。冻结数据位于独立的 `runtime/poc123/workflow3-20261218`。以下为当时的执行方式，付费模式共用原 30 元台账。复现实验需要下文的模型配置、前端构建、Playwright、Docker 和 PostgreSQL。先核对 [源文件指纹](../../docs/PoC实验设计/三架构对照-20261218/源码指纹.json) 与当前实现，再为新运行另设输出目录、台账标识和评审文件，不要用本次分数评新答。

~~~powershell
$py = '.\backend\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path -LiteralPath backend).Path + ';' + (Resolve-Path -LiteralPath scripts).Path + ';' + (Resolve-Path -LiteralPath runtime/poc123/browser).Path
$env:PYTHONIOENCODING = 'utf-8'
& $py scripts/poc123/workflow3.py
& $py scripts/poc123/workflow3.py --replay
& $py scripts/poc123/workflow3.py --web
& $py scripts/poc123/workflow3_report.py --freeze
~~~

无参入口核对题目和快照，不发送模型请求。第二、三条脚本调用会用外部服务，已完成回放不会覆盖。网页首次启动遇到 Playwright 未在模块路径中的问题，补入已安装目录后执行，失败步骤未发出模型或搜索请求。网页使用项目内原有测试构建，改用 workflow 的服务端配置，开放范围仍走 Agent。最后一条核对本地计量台账，去除内部状态、批次标识和游戏引用等字段并冻结原答。AI 逐条判读见 [workflow3_review.py](workflow3_review.py)，新一轮必须单独判读。[运行脚本](workflow3.py) 与 [对读模板](workflow3_view.html)均保留在本目录。

[提交正文](../../docs/课程提交文件/阶段三/ELYSIUM-PoC评估.md) · [逐题记录、费用和口径](../../docs/PoC实验设计/实测-20261217/README.md) · [题库](../../docs/PoC实验设计/实验题库.md)

## 只核对已交记录，无外部调用

在仓库根目录执行。检查器只用 Python 标准库，读 114 行记录、诊断表、模型请求明细和脱敏 JSONL，复算主要分母、字数、双成功时间、计费和链接。它不能替代答案语义复核。看板已经生成，第二条命令仅在需要重建同一批看板时使用。

```powershell
py -3 scripts/poc123/check.py
py -3 scripts/poc123/dashboard.py
py -3 scripts/poc123/retest_report.py
py -3 scripts/poc123/retest_view.py
```

第三条命令核对[完整复测及卡片专项](../../docs/PoC实验设计/复测-20261217/README.md)。它校验原答摘要哈希、114 行逐题条件、记录索引、用量、逐条判分、引用映射及专项范围。第四条按已公开的记录重建[原答对读页](../../docs/PoC实验设计/复测-20261217/原答对读.html)。仅需复核时运行第一、三条即可。两份检查脚本都用 Python 标准库，需开启断言。

## 修复过程与版本对应

1. 首测用 `bf29dc7`，临时诊断见 [diagnose.py](diagnose.py)。完整复测使用[完整复测指纹](../../docs/PoC实验设计/复测-20261217/源码指纹.json)对应的六个模块。卡片专项对应[专项指纹](../../docs/PoC实验设计/复测-20261217/卡片专项源码指纹.json)。[差异文件](../../docs/PoC实验设计/复测-20261217/卡片修正.patch)方向为完整复测到卡片专项。卡片专项后只整理了正则标志的写法和导入换行。若需复核指纹，请在独立副本中保留 UTF-8 和 LF，先用 `git -c core.autocrlf=false apply --reverse` 反向应用[格式差异](../../docs/PoC实验设计/复测-20261217/格式整理.patch)还原专项版本，再反向应用卡片修正还原完整复测版本。不要在原有记录目录切换版本继续写入。
2. 使用下文相同的环境与独立运行目录。完整复测由 [retest.py](retest.py) 依次指定 `--paired`、`--profiles`、`--guides`、`--live`、`--follow`。第一项依原表顺序运行 48 条，追加 X01–03。网页任务需要下文的前端构建、Playwright 和 Docker。追问前先审查本轮回答，仅补被问到且题库已知的事实，[retest_replies.py](retest_replies.py) 只用于已留存的这一批。复测会检查源码指纹，运行数据单放在 `runtime/poc123/retest`。
3. 卡片修正后，[retest_cards.py](retest_cards.py) 的 `--cards` 在 `runtime/poc123/retest_cards` 另存 15 条固定资料推荐。仅选择两次完整批次中曾失分的 C/D/T 推荐与三条新问法。所有轮次共用同一费用台账。上述运行模式会调用外部模型。
4. [retest_review.py](retest_review.py) 的逐条判断与两个脱敏批次的 SHA-256 绑定。仅当本地仍保有这批原始回合时，`retest_report.py --publish` 才可重新生成本批脱敏文件和统计表，操作只写本地。新一批应使用独立目录和独立评审，不能改哈希沿用旧分数。手工复核意见另存，避免重新生成时覆盖。

## 独立复跑，会调用付费服务

使用单独的工作副本及全新运行目录。使用 [项目依赖](../../backend/pyproject.toml)，本次实际环境见[实测说明](../../docs/PoC实验设计/实测-20261217/README.md)。本轮 HTTP 计量同时覆盖 httpx 与 OpenAI SDK 使用的 httpx2。若重放环境没有 httpx2，需要安装本轮的 httpx2 2.18.0，或还原本轮 SDK。模型端点限定为 https://api.deepseek.com，型号为 `deepseek-flash`。项目根目录本地环境需有 `RECOMMENDATION_MODEL_API_KEY`、`TAVILY_API_KEY`、`TAVILY_API_KEY_BACKUP`，不要提交实际值。

[run.py](run.py) 复用项目 EvaluationLibrary 和真实 Agent。每次正式任务独立创建上下文，除题库规定的同一会话追问。库与记录在引擎回放中用内存适配器。检索资料见 [cards.py](cards.py)，判分条件与对话见 [cases.py](cases.py)。[meter.py](meter.py) 在测试进程内对 HTTP 请求做用量记录，按输入范围和最大输出预留高峰费用，成功后用回执结算。额度、起始余额及中间记录只在 Git 忽略的 `runtime/poc123` 中，已有文件跳过，不能当成新一轮。总预留上限 30 元，每次搜索保守预留 0.064 元。按主 Key 初始剩余量跟踪使用，在达到该量后重新查询额度，确认耗尽且备用有额度才改用备用，网络错误不换 Key。不要重置同一轮的计费台账。

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path -LiteralPath backend).Path + ';' + (Resolve-Path -LiteralPath scripts).Path
$env:PYTHONIOENCODING = 'utf-8'
& $py scripts/poc123/links.py
& $py scripts/poc123/run.py --compare 1 48
& $py scripts/poc123/groups.py --profiles
& $py scripts/poc123/groups.py --guides
& $py scripts/poc123/meter.py
```

- 单独比较一对可用 `--compare 1 2`。W、T 的序号对应 03 表，W 默认 30 秒、T 默认 50 秒。两轮反序，按行串行执行。回放检索按关键词命中数排序，最多 4 段。轮数按两次模型决策之间的检索批次划分，同时发出的查询算一轮。
- [supplements.py](supplements.py) 仅适用于本轮首答。复跑时逐条查看首问，重新填写实际追问所需内容，之后执行 `& $py scripts/poc123/groups.py --supplement`。每个任务最多补一次。攻略上游失败时注入的固定前文列在 [groups.py](groups.py)，输出以 `-fixed` 标记，保留阻塞事实。
- [diagnose.py](diagnose.py) 无参数运行只验证检索词结构，使用无网络工具。完成攻略首测后，`& $py scripts/poc123/diagnose.py --versioned` 会再次调用模型，复跑 17 道指定版本的题，前缀 V。运行时只改本进程的查询处理，应用源码不变。
- [review.py](review.py) 是本次 AI 判分记录。[export.py](export.py) 只供持有本轮私有运行文件的人重建此次导出，校验回答哈希后才允许复用评分。新一轮需要重新判分，并保存到新目录。不要将原始运行目录、环境文件或账号余额放入作业。
- 计时使用单调时钟，网页使用浏览器时钟。运行期间首轮采集与补测分进程执行，曾在 Python 事件循环关闭时出现异步客户端清理警告。提交前将主批次切换为同一事件循环，未重跑或改写已完成回合。所有用量与任务输出已按 ticket 对照。

## 网页抽查

需要本机 Docker、postgres:17-alpine、项目已安装前端依赖、Playwright 和 Chromium。浏览器工具及前端构建放在本次临时目录。已安装 Chromium 1228 时自动使用，否则用 Playwright 的默认 Chromium。脚本创建随机命名临时数据库，仅绑定环回地址，使用独立合成账号和平台快照，退出时停止临时容器。

```powershell
& $py -m pip install playwright==1.66.0 --target runtime/poc123/browser
Push-Location frontend
& .\node_modules\.bin\vite.cmd build --outDir ../runtime/poc123/dist
Pop-Location
& $py scripts/poc123/live.py --live
& $py scripts/poc123/meter.py
```

[网页脚本](live.py)通过本地 FastAPI 注册、授权和准备游戏库，点击实际页面并检查任务接口。L01、L02 分别新建推荐会话。L03、L04 保持同一攻略会话。截图、响应、首反馈及最终可见时间分别留存。正式运行中，首次网页构建检查发现旧构建禁用了开放范围，因此改用本次源码构建。之后用无障碍名称定位游戏封面，后两条攻略在重新创建的同配置测试库执行。
