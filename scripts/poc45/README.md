# 复现实验四、五

[报告与证据](../../docs/PoC实验设计/实验四五-20261218/README.md) · [交接与输入](../../docs/PoC实验设计/对话交接/实验四五-画像验证.md)

使用仓库根目录 PowerShell 和现有后端开发环境。工作区包含未提交的产品改动，复跑前对照[实测指纹](../../docs/PoC实验设计/实验四五-20261218/环境.json)。各次运行在 `runtime/poc45` 下使用不同目录。以下操作不改变日常引擎和用户库。

## 只复算原始证据

无需数据库、模型或网络。复算 24 行、60 行及 9 个检查点，另算两组已知别名对自由类别的影响。

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = (Resolve-Path backend).Path + ';' + (Resolve-Path scripts).Path
$env:POC45_RUN = 'offline-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$source = 'docs/PoC实验设计/实验四五-20261218'
$run = Join-Path 'runtime/poc45' $env:POC45_RUN
& $py scripts/poc45/common.py
foreach ($file in '04-模型.jsonl','04-任务与存储.json','初跑.json') {
    Copy-Item -LiteralPath (Join-Path $source $file) -Destination $run
}
& $py scripts/poc45/score.py
& $py scripts/poc45/structure.py
```

`score.py` 用原始数组、最终待审操作和题库语义对照逐项计数。检查旧值、版本、重复决定和新会话读值。题目解释及同义值只针对这批冻结回执，新的真实输出需重新复核。P08、P09、P19 的额外函数诊断不计分。结果应为 A 11/4/4、B 11/1/4、W 6/0/9，按正确、误提、漏提排列。M20 的有效事实数依次为 16、6、14。

## 重走任务与数据库

沿用上面的 Python 和路径设置。需 Docker Desktop 已运行且本地已有 `postgres:17-alpine`。无需手工提供数据库地址。脚本创建只绑定 127.0.0.1 随机端口的独立容器，随机口令和内存数据目录仅本次有效，子进程的 TEST_DATABASE_URL 和 DATABASE_URL 同指临时库，每个测试新建 schema，结束自动停止并移除该容器。测试使用本地模型及搜索夹具。不要对日常库直接执行测试文件。

```powershell
$env:POC45_RUN = 'replay-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
$run = Join-Path 'runtime/poc45' $env:POC45_RUN
& $py scripts/poc45/common.py
Copy-Item -LiteralPath (Join-Path $source '04-模型.jsonl') -Destination $run
& $py scripts/poc45/isolated.py --full
# 保留 pytest 的失败结果，核对 tests.xml 后再对完整的 49 份任务记录计分
& $py scripts/poc45/score.py
& $py scripts/poc45/common.py
```

`--smoke` 只试 P03、P06、P22，不能汇总全卷。实测 `--full` 返回非零，87 项中 86 通过、1 项既有攻略目标断言失败。详情见 [回归记录](../../docs/PoC实验设计/实验四五-20261218/回归.json)。W 在真工作流中替换模型、检索，B 由固定答复回送原提取数组。两路均执行真实任务与个人记录接口。新目录未复制首跑时，汇总不含历史重复比对字段。

## 重新采集模型原答（会计费）

仅在仍有预算和授权时使用。沿用现有 .env 模型与 `runtime/poc123/ledger.db` 的原子预留、回执结算和共享 30 元上限。不要删除、复制或重置账本。每题按顺序调用一次。新目录禁止覆盖已有模型文件。无需跑推荐或攻略生成，也不调用搜索。

```powershell
$env:POC45_RUN = 'live-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
& $py scripts/poc45/common.py
& $py scripts/poc45/extract.py --live
& $py scripts/poc45/isolated.py --full
```

保留每次模型原答及调用记录。模型输出可变，`score.py` 会拒绝给不同回执直接套用本轮逐题评语。按题库重新核对输出、范围、原话、字段、操作和额外信息后再汇总。只分享合成记录与非敏感运行参数。


## 2026 年 12 月 19 日 · 画像改进复测

[改进报告及逐题输出](../../docs/PoC实验设计/画像改进复测-20261219/README.md)。上方的 `--full` 是旧实现的回放方式，当前源码请使用以下命令。原始工作区并不等于当时的 HEAD。历史版本按原始输出离线复算，当前版本可重新走完整任务。

### 无网络复算

在根目录启动 PowerShell。每次创建新目录，保留共享账本和原始记录。复算只依赖已存档的数据，不会重新生成测试统计。

```powershell
$py = '.\backend\.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = (Resolve-Path backend).Path + ';' + (Resolve-Path scripts).Path
$src = 'docs/PoC实验设计/画像改进复测-20261219'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
foreach ($group in 'p1','p2','pairs','pairs2','pairs3') {
    $env:POC45_RUN = "offline-$stamp-$group"
    $dir = New-Item -ItemType Directory -Path "runtime/poc45/$env:POC45_RUN" -ErrorAction Stop
    if ($group -in 'p1','p2') {
        foreach ($file in '04-模型.jsonl','任务.json') {
            Copy-Item -LiteralPath "$src/$group/$file" -Destination $dir
        }
        & $py scripts/poc45/compare_profiles.py
    } else {
        Copy-Item -LiteralPath "$src/$group/配对原答.jsonl" -Destination $dir
        & $py scripts/poc45/compare_pairs.py
    }
    if ($LASTEXITCODE) { throw $group }
}
```

`compare_profiles.py` 对数字、空格和同义表述作有限归一，沿用原题的范围、操作、原话和目标检查。P21 同值重述单列。新答如有新表述须再审。配对脚本只对摘要匹配的 3 份原答加载逐题初评，其他输出留空待评。F01–06 看有记录的一侧是否给出满足目标的有据选择，F07–08 单列边界。两侧原答都要检查。

### 当前程序重跑 · 仅使用一次性 PostgreSQL

沿用上面的环境变量。需要 Docker 和本机已有的 PostgreSQL 17 镜像。无需模型或检索密钥。主回答与提取均回放，数据库、模型调用入口、过滤、提案、审核与读回使用实际程序。`--final` 包含全部后端测试和 49 条画像任务，`--phase1`、`--phase2` 选择相同范围的专项回归，名称不会自动切换历史代码。

```powershell
$env:POC45_RUN = "profiles-$stamp"
& $py scripts/poc45/common.py
Copy-Item -LiteralPath "$src/p2/04-模型.jsonl" -Destination "runtime/poc45/$env:POC45_RUN"
& $py scripts/poc45/isolated.py --final
if ($LASTEXITCODE) { throw '请核对 tests.xml' }
& $py scripts/poc45/compare_profiles.py

$env:POC45_RUN = "cards-$stamp"
& $py scripts/poc45/common.py
Copy-Item -LiteralPath "$src/pairs3/配对原答.jsonl" -Destination "runtime/poc45/$env:POC45_RUN"
& $py scripts/poc45/isolated.py --cards
```

`--cards` 逐次检查模型输入、提示开头及检索词，回放第三轮模型返回值，验证 16 个任务的选择与攻略保持一致，并检查紧凑卡片能否显示已验证的功能。该模式不加载计费客户端。它只能检验已存回执在当前程序下的表现。

### 重新采样 · 会计费

确认共享账本存在且预算足够。仅需重新测应用时只运行第二段。务必使用新目录。切勿清空账本。每题使用新合成账号，公开检索由脚本所列虚构游戏资料代替。实验四的提取请求只发入口和合成原话。配对实验使用手动维护的已确认记录，避免混入提取效果。

```powershell
$env:POC45_RUN = "profile-live-$stamp"
& $py scripts/poc45/common.py
& $py scripts/poc45/extract.py --live
if ($LASTEXITCODE) { throw '检查模型回执和账本' }
& $py scripts/poc45/isolated.py --phase2
& $py scripts/poc45/compare_profiles.py

$env:POC45_RUN = "pairs-live-$stamp"
& $py scripts/poc45/common.py
& $py scripts/poc45/isolated.py --pairs
if ($LASTEXITCODE) { throw '检查配对记录和账本' }
& $py scripts/poc45/compare_pairs.py
```
