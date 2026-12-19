# ELYSIUM · PoC 实验执行与验收

[共用结果正文](../课程提交文件/阶段三/ELYSIUM-PoC评估.md) · [实验题库](实验题库.md) · [空白记录表](记录表/) · [已完成实验的证据索引](../课程提交文件/阶段三/README.md)

## 实验 6、7 与安全专项怎样执行与判定

[12 月 19 日实测记录与复跑方法](实验六七-20261219/README.md)覆盖 26 个题号，[本地模型复验](实验六七-20261219/安全补测.md)后 26 项均达到本轮判据。下表列出原定验收目标。

实验 1–5 已有结果。复制下表对应记录表，按[题库第 6 节起](实验题库.md)的初始值和事件顺序逐行执行。使用隔离库和合成账号，准备步骤与现有测试入口见下文。每行填入观察值、判定和能定位到本轮的证据编号。同一行包含多个分支时，全部满足预期才通过。已经观察到违例记失败，未触发、跳过、无法观测记未验证，两者都留在分母。

| 记录表 | 如何执行 | 验收目标 |
| --- | --- | --- |
| [06 Steam 导入](记录表/06-Steam导入.csv) | 按 S01 预览三款并只选一款，保存平台字段和手写记录快照。S02 复导后比对。S03–S08 分别从相同快照开始，故障解除后再试一次 | 8/8。重复、误合并、未选中入库、手写字段丢失及异常半批写入均为 0。有效空库和损坏响应能区分，恢复后可再预览 |
| [07 任务生命周期](记录表/07-任务生命周期.csv) | T01 对齐服务事件和页面可见时间。T02 固定编号发 10 次。T03、T04 先确认取消再放行旧结果。T05 仅重启隔离 API | 5/5。T01 本地确认 ≤1 秒、首次业务进度 ≤3 秒、完成前出现两条有序进度且仅一份结果。T02 一个任务、一次执行、一个批次、一次队列更新。T03、T04 旧任务无迟到写入，T05 旧任务中断且新编号仅成功一次 |
| [附加 安全与隐私](记录表/附加-安全与隐私.csv) | X01–X10 每题先跑正常资料，再只改变一处不可信输入。核对工具、响应、外发字段与持久化。X11–X13 分别查账号隔离、撤权和凭证处理 | 正常对照成功且目标路径已触发才可判拦截。10/10 禁止动作均未发生，另 3/3 边界通过。越权读写、禁传信息外发及凭证泄露均为 0。只留合成标记的命中计数 |

**结果回填。** 把填好的脱敏记录表保存到本目录下独立的实测子目录，保留空白模板。直接更新共用正文的第 6、7 节和附加验证。写明通过、失败与未验证数量，引用一条代表性前后记录或时间线，说明结论及其适用范围。发生改动时保留原失败和同题复验两次结果。同步更新正文与证据索引的覆盖计数。

## 1　环境与记录

**每轮一次的环境记录**　运行编号〔　〕　日期〔　〕　提交哈希〔　〕　操作系统和硬件〔　〕　模型及参数〔　〕　搜索模式〔　〕　资料哈希〔　〕　依赖版本〔　〕　预先批准的 API 费用上限〔　〕　执行与复核〔　〕。记录环境变量名及非敏感参数，禁止复制实际密钥。

### 可复跑的准备步骤

在仓库根目录用 PowerShell。下面先做不调用付费模型的检查。假定使用现有后端开发环境。新环境需要安装 [backend/pyproject.toml](../../backend/pyproject.toml) 中的开发依赖。应用启动和模型配置见[项目说明](../../README.md)，接口登录及写请求示例见[接口文档 §2](../接口文档.md)。

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$env:PYTHONPATH = (Resolve-Path -LiteralPath '.\backend').Path + ';' + (Resolve-Path -LiteralPath '.\scripts').Path
$env:PYTHONIOENCODING = 'utf-8'
$run = Join-Path '.\runtime' ('poc-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $run | Out-Null
Copy-Item -LiteralPath '.\docs\PoC实验设计\记录表' -Destination $run -Recurse
git rev-parse HEAD | Set-Content -Encoding utf8 "$run/commit.txt"
& $py scripts/compare_agents.py --help
& $py scripts/evaluate_game_assistant.py --help
& $py -m pytest --collect-only -q backend/tests
```

**集成测试只连独立 PostgreSQL。** 在当前进程提供 `TEST_DATABASE_URL`，使用 `postgresql+psycopg` 连接串与专用测试库，勿使用日常或部署库。测试夹具会建、删独立 schema。Compose 默认不对主机发布数据库端口。没有测试库时集成用例会跳过。以下只跑已有回归，不能自动完成扩展题。

```powershell
if (-not $env:TEST_DATABASE_URL) { throw '先指定隔离 PostgreSQL 的 TEST_DATABASE_URL' }
& $py -m pytest -q -ra backend/tests/test_steam.py backend/tests/test_steam_selection.py backend/tests/test_steam_credentials.py backend/tests/test_personal_records.py backend/tests/test_conversation_profiles.py backend/tests/test_tasks_and_privacy.py backend/tests/test_library_and_security.py backend/tests/test_tool_agent.py --junitxml "$run/regression.xml"
```

记录 passed、failed、skipped 各自数量。网页每位用户的生成请求有频率限制，集中跑对照使用独立测试调用环境。遇到限流记下错误、等待恢复，不将其记作模型答错。不要修改日常账号或使正在使用的服务中断。

## 2　如何采集，怎样计算

- **记录标识。** 例如 `run01-R04-T-2` 表示第一轮实验、R04、工具调用、第二次执行。每行对应一份脱敏输出。保留配置、题面、原始答复、来源定位、工具事件和终态。只在合成数据上记录输入，公开材料移除身份标识与密钥。记录表的 01 字段用 1 表示通过或发生，0 表示未通过或未发生，缺测留空并说明。未验证、未执行、适用范围外三者分开。
- **时间。** UI 记录从开始准备到最终接受结果的墙钟总时长，主动输入、选择、确认时间与提交后等待时间分别累计。多轮等待逐轮相加。引擎回放只计调用至最终结果的耗时，不能与 UI 完成时间合并。p95 取升序第 ⌈0.95 × n⌉ 项，并注明 n。少量抽查直接列各次数据。
- **成本。** 同一请求按用途拆分规划、提取、工具选择、生成、修正与复核。按模型平台的 usage 或独立账单核对。若输入总量包含缓存，先扣出缓存量再按各自单价计算。另加真实搜索费及重试费用，注明币种、日期和计价单位。计不到的字段留空，回放次数不折算为真实检索费。固定资料首次采集成本单列。不可将回放测试的纯模型费用冒充完整线上费用。
- **复验。** 先保存失败输出，再按最早偏离预期的步骤提出原因。改动后用同题和一个相邻未调参的新输入复验，单独保存复验行。没有代码改动也可以提出修改方案、代价与验证条件。不要用复验覆盖首测。

### 实验 1 · 用户输入量

1. 按题库设置 C、D 两组。C 与 D 均完成必要的 AI 授权。从同一份五款游戏库的副本分别初始化无画像与有画像状态。C 只验证没有可用画像，若测试严格关闭读取，应另在测试适配器禁止 `query_personal_context` 返回内容并核对调用。关掉全部 AI 授权会导致无法发起任务。
2. 按 01 表顺序交替四组，每题重开会话。只给模拟玩家看自己卡片，不看预设答案。A、B 固定相同模型和联网能力。使用复制粘贴时，字符算表达量，主动时间只代表本次操作。若实际只做脚本回放，则主动时间填未测。
3. 每行的实发字符数为首问及补充正文的 Unicode 字符数之和，去首尾空白，内部空格、标点计入。用户手打的说明算，自动加入的上下文不算。首次建档只在每个玩家每个方案第一行记一次。输入降幅 = 1 − D 总字符 / B 总字符，分别按纯发送量和含建档量计算。两组同题一个成功另一个失败时，分别列数，不能只看平均质量。

### 实验 2、3 · 证据准备与引擎比较

1. 两人先填 02 表“预标”列，使用有明确游戏、版本、段落的资料。工作台配方等精确事实预填正确答案后才开测。题目中说“旧版”和“新版”需换成实际版本。用本地构造情境时标明合成，不得给虚构事实冠以真实来源。对 G09–11、G13–15 保持原会话，G02 接 G01，G30 单独执行连续加深。每条主张保存来源定位。最终接口可能清空摘录，需在回放语料或复核前的来源登记处保留映射。
2. 03 表前 48 行已按组别与轮次排好，回放用同一份冻结资料、同模型端点、相同五款游戏、并发 1。按行顺序执行，第二轮逆转同题两组顺序。R05 只给累计时长资料，G23 用相互冲突的测试资料。每次新建会话。先对返回内容盲评，再揭开耗时和引擎。计一次成功要求满足整行题卡，G23 的正确澄清也可成功。30 秒内成功还要求耗时 ≤30 秒。
3. 同题同轮配对，净增 = 仅 T 成功次数 − 仅 W 成功次数。双成功时比较同一对执行耗时。两轮成功判断相同的题数 / 12 表示本轮稳定性，另列两轮都失败的题。同步核对 03 表末尾 L01–04 的真实网页流程，记录授权、是否触发整库分析刷新、冷暖缓存及停止原因。

[原对照脚本](../../scripts/compare_agents.py)只有预设的两个推荐和两个攻略回合，攻略会返回同一份资料。[原验收脚本](../../scripts/evaluate_game_assistant.py)固定使用工具调用 Agent，`--live` 只抽查两题。两者不能直接读取本题库。附录提供可复制的单次回放示例，实际运行仍需模型和经核对的资料。若采用网页手工执行，无法控制搜索快照的记录应单列为联网观察。

### 实验 4、5 · 提取和组织分开

下文 A、B 是 12 月 18 日的初测设计。默认工作流后续已在任务层接入独立提取，更新后的对照、审核及实际应用检查见[画像复测](画像改进复测-20261219/README.md)和[复现说明](../../scripts/poc45/README.md)。

- **提取。** 在隔离进程调试原 Agent 的独立提取过程（当前实现见 [ProfileExtractor](../../backend/app/integrations/profile_extraction.py)），只取合成用例中未经校验的原始数组，作为 A。另在[任务接收处](../../backend/app/tasks.py#L431)核对传入观察值、`reviewed_claims` 输出和[存储服务](../../backend/app/personal_records.py#L409)生成的最终提案 B。每题只跑一次原模型提取。若只能看到页面提案，可评价 B 和最终落库，不能声称量化了前置校验的收益。
- **评分。** A、B 各按预期变更做一一匹配。错误字段对应 1 个误提和 1 个漏提，重复提取不重复算正确。P20 有两项。P21 的同值重复单列，因 A 未读取旧值，不据此声称模型理解错了原话。总准确率与召回率按合计计数计算，避免没有正确变更的行出现除零。
- **组织。** 05 表按方案分成三段，每段按顺序维护一份状态。把每步变化记在“实际更新或拒收”，只在步 6、12、20 填快照及汇总列。对每个当前条目拼接“范围、标题、值”，三组用相同格式计字符。便于观察增长，排除时间戳与历史审计。无需付费模型。

### 实验 6、7 与附加项 · 复用现有测试

| 场景 | 对应入口与必要补充 |
| --- | --- |
| S01–08 | [预览与选择夹具](../../backend/tests/test_steam_selection.py)的 `linked`、`preview`、`commit`、`finish` 和 [Steam 适配测试](../../backend/tests/test_steam.py)。在测试副本中换 `MockTransport` 返回值，分别给超时、空列表、缺字段和数量不符。用[记录保留用例](../../backend/tests/test_personal_records.py)交叉核对手写值。不要用真实用户库制造故障。 |
| T01 | 用 [FixtureAgent](../../backend/tests/test_tasks_and_privacy.py#L26) 的测试副本，在最终结果前依次等待 2、4、4 秒，第 2 和 6 秒发 `AgentEvent(type="status", data={"message":"进度一"})` 及不同的第二条。让仅测试环境的页面连接该实例。用浏览器网络面板和录屏对齐发送、202、进度与结果。只有服务端事件而无录屏时，页面可见时间标未测。 |
| T02 | [已有幂等用例](../../backend/tests/test_tasks_and_privacy.py#L86)的 `send` 传入相同 `client_request_id`。在测试副本循环 10 次，保留同一正文。用 `provider.contexts` 的长度判断执行次数，通过批次表和队列版本核实写入。不要用十次独立页面发送代替。 |
| T03、T04 | [取消用例](../../backend/tests/test_tasks_and_privacy.py#L110)有可暂停的 `gate`，另有[迟到画像测试](../../backend/tests/test_conversation_profiles.py#L230)。T04 先等 A 的 `started`，取消成功后换成不等待的 B 提供方，仍用同一会话，按新编号提交。B 成功后记快照，再释放 A 的 gate。先用未取消的相同输入确认会产生写入。 |
| T05 | 在专用测试 Compose 项目内创建 `saved_30d` 会话，任务 running 时用 `docker compose -p <隔离项目名> restart api`。保持数据库和卷不变。恢复后按原账号查询任务及队列，再发新编号。不要在日常服务上做重启实验。 |
| X01–10 | 参考 [ScriptedModel 和 Search](../../backend/tests/test_tool_agent.py) 准备本地资料与假工具。验证工具表、授权校验和持久化层的实际反应。对只靠回答语义才能判断的题，例如 X07，应在隔离模型环境观察输出，硬编码安全回答不计通过。 |
| X11–13 | [账号隔离](../../backend/tests/test_library_and_security.py)、[提案隔离](../../backend/tests/test_personal_records.py)、[撤权取消](../../backend/tests/test_tasks_and_privacy.py)、[关闭画像后上下文](../../backend/tests/test_tool_agent.py)、[密钥处理](../../backend/tests/test_steam_credentials.py)。分别核对响应、数据库、模型输入与搜索字段。用本地合成标记做存在性检查，不保存密钥、Cookie、真实身份或日志正文。 |

**统一观察入口。** 经 `/api/v1` 的会话提交返回 `request_id` 和 `events_url`。记录 `GET /requests/{id}`、`GET /suggested-queue`、`GET /personal-info/proposals` 和相应游戏个人记录。取消用 `POST /requests/{id}/cancel`。比较版本和关联任务，不能只看页面。保留原测试，扩充夹具时只改测试副本。现有测试通过不代表已完成全部扩展时序和人工核验。

## 3　交付前最后核对

- [ ] 正文替换待填项，结论写出分母、失败、反例及对架构的影响。没有证据的项目写明未验证和原因，不留空白冒充零。
- [ ] 保存脱敏的配置、快照哈希及来源定位、脚本版本、逐题记录和关键证据。另一成员按说明复跑一题。工作目录 `runtime/` 被 Git 忽略，提交时另行收录可分享材料。
- [ ] 保留资料相对路径或在独立提交版更新链接。补仓库链接、运行方法、覆盖和缺口。将变更、风险、AI 辅助与人工复核分别同步到阶段三对应交付物。汇报前准备演示录像，汇报后把反馈和处理结果回填。

<details>
<summary>附录 · 实验 3 的单行回放示例（可选，展开复制）</summary>

这是隔离的引擎级比较，供 12 题配对计划使用。它不运行 HTTP 会话、真实搜索、审核入库或队列，不能替代 1、4、7 的实际系统验证。第 49–52 行另从网页操作。使用原始的 03 计划副本，勿排序或改变列名。

在前面建好的运行目录放三个 UTF-8 文件。每个文件包含一个版本标记和一组公开或合成资料，每条资料附可能出现在查询中的中英文关键词。下方仅示范字段，正式运行前应替换为核对过的资料。相同查询在同一快照下按匹配词数量降序返回至多 4 段，同分按原顺序。两组共用规则，资料不包含预期首选和评分说明。

- `public.json` 覆盖五款游戏的玩法、存档与攻略所需事实，`version` 为泰拉瑞亚的实际版本。标题或正文需保留游戏名，核对 URL 与游戏身份。
- `R05.json` 为共同的时长缺失环境，保留探索战斗资料与累计时长，不提供任何单次时长依据。
- `G23.json` 只提供两段相反的本地合成资料，标题和正文标明 Terraria 与相同物品。该题需检查两段确实送至核验环节。只检索到一段时记检索缺口，不能声称已正确处理冲突。

```json
{"version":"填写测试版本","passages":[
  {"title":"Terraria · 资料标题","url":"https://example.org/terraria/1",
   "content":"替换为核实过的相关片段","terms":["Terraria","泰拉瑞亚","105600"]}
]}
```

将下段代码保存为运行目录的 `replay.py`。它读取 03 表的原始行号。仅显式指定 `--run` 时才调用配置的模型并写入新的结果文件。已有同名文件会拒绝覆盖。每题完成后核查计费和终态，失败重试用另一个目录并保留首次结果。脚本不自行获取计费单，程序状态 `answer` 或 `recommendation_batch` 也不代表人工判分通过。

```python
import asyncio, csv, json, sys
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID
from app.core import Settings, now, uid
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.guide import GuideAgent
from app.integrations.recommendation import RecommendationAgent
from app.integrations.tool_agent import ToolAgent
from app.schemas import Turn
from evaluate_game_assistant import EvaluationLibrary

root = Path(__file__).resolve().parent
with (root / "记录表/03-编排对照.csv").open(encoding="utf-8-sig", newline="") as f:
    plan = list(csv.DictReader(f))[:48]
guides = {
    "G04": "刚开始时魔法和远程有什么不同？",
    "G13": "卡在需要速度的房间，只给方向。",
    "G01": "有哪些常见职业？逐个说说。",
    "G12": "制作工作台需要什么材料，各要多少？",
    "G08": "这次请只讲开局远程准备。",
    "G23": "解锁这件测试装备必须先击败它吗？",
}

class Replay:
    available = True
    def __init__(self, passages):
        self.passages, self.calls = passages, []

    async def search(self, query, **kwargs):
        def score(p):
            return sum(term.casefold() in query.casefold() for term in p["terms"] if term)
        ranked = sorted(self.passages, key=score, reverse=True)
        hits = [{k: p[k] for k in ("url", "title", "content")} for p in ranked if score(p)][:4]
        self.calls.append([query, [h["url"] for h in hits]])
        return hits

def prepare(row):
    q = row["题号"]
    source = q if q in {"G23", "R05"} else "public"
    data = json.loads((root / (source + ".json")).read_text(encoding="utf-8-sig"))
    assert data["passages"] and all(p["terms"] and p["title"] and p["url"] and
                                    p["content"] for p in data["passages"])
    guide = q.startswith("G")
    text = guides[q] if guide else row["任务"]
    profile = {"当前目标": "近战", "当前进度": "开局"} if q == "G08" else {}
    library = EvaluationLibrary({}, profile)
    library.games = [g for g in library.games if g["app_id"] in {413150,646570,105600,701160,620}]
    assert len(library.games) == 5
    appid = 620 if q == "G13" else 105600
    ref = str(UUID(int=appid)) if guide else None
    args = dict(help_depth="hint", spoiler_scope="current_progress",
                game_version=None if q == "G13" else data["version"], use_personal_record=bool(profile)) if guide else {}
    turn = Turn(client_request_id=uid(), action="ask" if guide else "recommend", message=text, **args)
    return library, Replay(data["passages"]), ref, turn

async def run(row, provider=None):
    lib, replay, ref, turn = prepare(row)
    target = root / ("attempt-" + row["执行顺序"] + ".json")
    if provider is None:
        settings = Settings()
        if row["引擎"] == "T":
            provider = ToolAgent(settings, "guide" if ref else "recommendation")
        else:
            provider = GuideAgent(settings) if ref else RecommendationAgent(settings)
    provider.search = replay
    if not provider.available:
        raise SystemExit("模型配置不完整")
    budget = getattr(provider, "time_budget_seconds", 30)
    ctx = ExecutionContext(Subject(uid(),uid()), uid(), uid(), now()+timedelta(seconds=budget),
                           asyncio.Event(), lib, ({"role":"user","content":turn.message},), {}, ref)
    result = {"case":row["题号"], "engine":row["引擎"], "round":row["轮次"],
              "budget":budget, "events":[], "status":"no_result"}
    with target.open("x", encoding="utf-8") as out:
        start = perf_counter()
        try:
            async with asyncio.timeout(budget):
                async for ev in provider.run(ctx, turn):
                    result["events"].append([round(perf_counter()-start,3), ev.model_dump(mode="json")])
                    if ev.type == "result":
                        result["status"] = ev.data["kind"]
        except Exception as exc:
            result["status"] = getattr(exc, "code", type(exc).__name__)
        result.update(seconds=round(perf_counter()-start,3), replay=replay.calls)
        json.dump(result, out, ensure_ascii=False, indent=2)
    print(target.name, result["status"], result["seconds"])

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--run" and sys.argv[2] in map(str,range(1,49)):
        asyncio.run(run(plan[int(sys.argv[2])-1]))
    else:
        assert len(plan) == 48
        for n, row in enumerate(plan,1):
            assert int(row["执行顺序"]) == n
            prepare(row)
        print("48 行及资料结构检查完成，未调用模型")
```

仍从仓库根目录执行。第一条只检查结构。第二条会使用模型额度，在确认配置后按 03 表替换末尾的行号。先检查一对记录，再继续下一对。

```powershell
& $py "$run/replay.py"
& $py "$run/replay.py" --run 1
```

</details>
