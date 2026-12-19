"""M01–20. The reader never receives the gold state or event history."""

from collections import Counter
from copy import deepcopy

from common import compact, export, save, table

G, T = "整体", "泰拉瑞亚"
FIELDS = {
    "每次游玩时间": ("单次游玩时长", ""),
    "单局时长": ("单次游玩时长", ""),
    "当前章节": ("当前进度", "章节"),
    "最近完成": ("当前进度", "最近节点"),
    "最近里程碑": ("当前进度", "最近节点"),
    "目标": ("当前目标", ""),
    "玩法偏好": ("玩法偏好", ""),
    "模式": ("游玩环境", "模式"),
    "难度": ("游玩环境", "难度"),
}
LIMIT = {G: 5, T: 3}
ALIASES = {"单局时长": "每次游玩时间", "最近里程碑": "最近完成"}
QUESTIONS = [
    ("目前通常玩多久", G, {"单次游玩时长", "每次游玩时间", "单局时长"}, ""),
    ("这款游戏最近完成了什么", T, {"当前进度", "最近完成", "最近里程碑"}, "最近节点"),
    ("现在对文字有什么要求", G, {"文字"}, ""),
]
# Independent checkpoint keys from the question bank, indexed by scope and semantic subfield.
EARLY = {
    (G, "单次游玩时长"): "30 分钟",
    (G, "玩法偏好"): "喜欢种田",
    (T, "章节"): "开局",
    (T, "最近节点"): "击败史莱姆王",
    (T, "当前目标"): "准备弓箭",
    (T, "难度"): "专家",
}
MID = {
    (G, "单次游玩时长"): "60 分钟",
    (T, "章节"): "开局",
    (T, "最近节点"): "击败克苏鲁之眼",
    (T, "当前目标"): "修建基地",
    (T, "难度"): "专家",
    (T, "模式"): "单人",
}
EXTRA = {
    (G, "暂停"): "要能随时暂停",
    (G, "文字"): "要大字号且高对比",
    (T, "存档"): "家用电脑",
    (T, "建筑"): "保留出生点",
    (G, "输入设备"): "只用手柄",
    (G, "网络"): "优先离线",
    (T, "联机约定"): "不动队友仓库",
    (G, "音频"): "需静音可玩",
    (G, "设备空间"): "可用空间不足 15 GB",
    (T, "物资分配"): "保留最后一组木材",
}
GOLD = {"M06": EARLY, "M12": MID, "M20": {**MID, **EXTRA}}


def update(state, strategy, scope, title, value, remove):
    if remove:
        targets = [k for k, parts in state.items() if k[0] == scope and parts == {"": value}]
        if len(targets) != 1:
            return "未找到唯一目标"
        del state[targets[0]]
        return "撤回" + value
    field, part = title, ""
    if strategy == "A+":
        field = ALIASES.get(title, title)
    elif strategy in ("B", "C"):
        if title in FIELDS:
            field, part = FIELDS[title]
        elif strategy == "B":
            return "未预设，未收录" + title
        elif (scope, title) not in state and sum(
            s == scope and k not in {field for field, _ in FIELDS.values()} for s, k in state
        ) >= LIMIT[scope]:
            return "满额拒收" + title
    parts = state.setdefault((scope, field), {})
    prior = parts.get(part)
    parts[part] = value
    action = "新增" if prior is None else "同值不变" if prior == value else f"更新（原为{prior}）"
    return action + field + ("·" + part if part else "") + "＝" + value


def read(state):
    answers, visited, unrelated = {}, set(), 0
    for question, scope, titles, part in QUESTIONS:
        values = []
        for key, parts in state.items():
            if key[0] != scope or key[1] not in titles:
                continue
            target = part if key[1] == "当前进度" else ""
            if key not in visited:
                unrelated += len(parts) - int(target in parts)
                visited.add(key)
            if target in parts:
                values.append(parts[target])
        answers[question] = (
            "未知" if not values else ("冲突，" if len(set(values)) > 1 else "") + " / ".join(values)
        )
    return answers, sorted(visited), unrelated


def facts(state):
    return Counter(
        (scope, part or FIELDS.get(title, ("", ""))[1] or FIELDS.get(title, (title, ""))[0], value)
        for (scope, title), parts in state.items()
        for part, value in parts.items()
    )


def replay(rows, strategy):
    state, checks = {}, []
    lost = deleted = 0
    for n, r in enumerate(rows, 1):
        step, scope, event = r["事件"], r["范围"], r["原始事件"]
        assert step == f"M{n:02}"
        changes = []
        remove = event.startswith("撤回")
        for pair in event.removeprefix("撤回“").removesuffix("”").split("、"):
            title, value = pair.split("，")[0].split("＝")
            before = facts(state)
            action = update(state, strategy, scope, title, value, remove)
            changes.append(action)
            lost += action.startswith("满额拒收")
            field, part = FIELDS.get(title, (title, ""))
            for (s, name, old), count in (before - facts(state)).items():
                if (s, name) != (scope, part or field) or (remove and old != value):
                    deleted += count
        r["实际更新或拒收"] = "；".join(changes)
        r["证据文件或运行编号"] = f"{strategy}-{step}"
        if step not in GOLD:
            continue
        answers, visited, unrelated = read(state)
        gold, actual = GOLD[step], facts(state)
        assert len(gold) == int(r["检查点应保留事实数"])
        missing = [k for k, v in gold.items() if (*k, v) not in actual]
        stale = [f for f in actual if gold.get(f[:2]) != f[2]]
        foreign = [f for f in actual if (T if f[0] == G else G, f[1]) in gold]
        lines = [
            "、".join([s, t, "；".join((p + "＝" if p else "") + v for p, v in parts.items())])
            for (s, t), parts in state.items()
        ]
        r.update(
            当前状态快照=compact(lines),
            检查点有效事实数=len(gold) - len(missing),
            预设外保留数=sum(k in EXTRA and k not in missing for k in gold),
            过期数=len(stale),
            重复数=sum(actual.values()) - len(actual),
            容量损失数=lost,
            误删数=deleted,
            有效条目数=len(state),
            字符数=sum(map(len, lines)),
            三问答案=compact(answers),
            读取条目数=len(visited),
            无关事实数=unrelated,
            跨范围污染数=len(foreign),
            漏收数=len(missing),
            结论或未验证原因="，".join(["漏收" + x[1] for x in missing] + ["残留" + x[2] for x in stale])
            or "当前事实完整，无旧值",
        )
        checks.append(
            {
                **{
                    k: v
                    for k, v in r.items()
                    if k not in ("原始事件", "归一字段或动作", "实际更新或拒收", "范围")
                },
                "策略": strategy,
                "读取条目": compact(visited),
            }
        )
    return checks


if __name__ == "__main__":
    rows = table("05-画像结构.csv")
    assert len(rows) == 60
    runs = [[r for r in rows if r["策略"] == s] for s in "ABC"]
    assert all([r["原始事件"] for r in group] == [r["原始事件"] for r in runs[0]] for group in runs)
    sensitivity = replay(deepcopy(runs[0]), "A+")
    checks = [c for group in runs for c in replay(group, group[0]["策略"])]
    for r in rows:
        r.setdefault("跨范围污染数", "")
        r.setdefault("漏收数", "")
    export("05-画像结构.csv", rows)
    export("05-检查点.csv", checks)
    save("05-别名敏感性.json", sensitivity)
    for r in checks + sensitivity:
        print(
            *(
                r[k]
                for k in (
                    "策略",
                    "事件",
                    "检查点有效事实数",
                    "过期数",
                    "有效条目数",
                    "字符数",
                    "读取条目数",
                    "无关事实数",
                    "三问答案",
                )
            )
        )
