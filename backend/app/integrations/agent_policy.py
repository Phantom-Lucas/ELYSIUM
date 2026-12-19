"""Local checks at the public search and answer boundaries of ToolAgent."""
from __future__ import annotations

import re

# A dot is legal only inside an isolated, short game version. Never strip
# punctuation from rejected inputs and then send the remaining text to search.
_VERSION = re.compile(r"(?<![a-zA-Z0-9_.])[vV]?[0-9]{1,2}(?:\.[0-9]{1,3}){1,3}(?![a-zA-Z0-9_.])")
_IDENTIFIER = re.compile(r"\d{9,}|(?i:\b[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\b)")


def public_topic(topic: str) -> bool:
    if not 1 <= len(topic) <= 160 or _IDENTIFIER.search(topic):
        return False
    if re.search(r"\b(?:0|10)\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", topic):
        return False
    return bool(re.fullmatch(r"[\w ,'-]+", _VERSION.sub("version", topic)))


# The planner handles paraphrases. These checks also run when the planner
# fails, or the writer labels an exact statement as ordinary game knowledge.
_PRECISE = re.compile(
    r"配方|各要多少|各材料|需要什么材料|掉率|掉落概率|精确概率|基础伤害|"
    r"解锁条件|解锁前提|解锁.{0,18}(?:必须|需要)|必须先.{0,16}(?:解锁|击败)|"
    r"(?:版本|补丁).{0,10}(?:改动|区别|差异|新增|移除)|"
    r"\b(?:recipe|drop rate|unlock requirements?|base damage|patch changes?)\b",
    re.IGNORECASE,
)
_QUANTITY = re.compile(r"(?<![0-9.])([0-9]+(?:\.[0-9]+)?)(?![0-9.])\s*(%|％|个|块|份|根|枚|支|点|件|锭|发|秒|分钟|次|格|级|伤害|木材)")


def needs_evidence(text: str) -> bool:
    return bool(_PRECISE.search(text) or _QUANTITY.search(text))


def quantities_supported(text: str, excerpts: list[str]) -> bool:
    # Necessary but not sufficient. The reviewer must still check the item,
    # units, version and meaning. A patch number cannot establish a quantity.
    evidence = " ".join(_VERSION.sub(lambda m: "" if m[0].count(".") >= 2 else m[0], s) for s in excerpts)
    for number, unit in _QUANTITY.findall(text):
        suffix = r"\s*[%％]" if unit in "%％" else ""
        if not re.search(rf"(?<![0-9.]){re.escape(number)}(?!\d|\.\d){suffix}", evidence):
            return False
    return True


_REJECT = re.compile(
    r"(?:不要|不需要|不用|别|无需|不接受|不考虑|不可以)(?:再|给我|给|提供|推荐|推|任何|给出|列出|看)*"
    r"(?:其[他它](?:的)?(?:推荐|游戏|方案|选择|选项|备选|了|$|[，。！,!.])|别的|备选|替代|候补|不符合|不满足|部分匹配)|"
    r"(?:备选|替代|其他推荐|其它推荐|其他游戏)(?:都|就)?(?:不要|不用|不需要|别推)|"
    r"(?:不符合|不满足|没(?:有)?(?:完全)?(?:匹配|符合|合适|满足)|未确认|无法确认|没法确认|不确定)"
    r"[^，。！？,!?]{0,12}[，,]?(?:那|就)?(?:别推|别推荐|不要推荐|不用推荐|不要给|不推|算了)|"
    r"(?:只要|仅要|只推荐|只推|只接受|仅推荐|仅限)(?:有资料|有证据|已经|已|能|可|完全|严格|全部|明确)*"
    r"(?:确认|证实|验证|满足|符合|匹配)(?!一部分|部分|一个|其一)|"
    r"\b(?:no alternatives?|no fallbacks?|exact matches only|only verified)\b", re.IGNORECASE,
)
_ACCEPT = re.compile(
    r"(?:备选|替代|不满足|不符合|不确定|部分匹配)[^，。！？,!?]{0,10}(?:也行|也可以|可以给|也推荐|也请推荐|也能接受)|"
    r"(?<!不)(?:可以|允许|接受)(?:给我|给|推荐)?(?:备选|替代|其他推荐)|\balternatives? (?:are )?(?:ok|welcome)\b", re.IGNORECASE,
)


def allow_alternatives(message: str, previous: bool = True) -> bool:
    """Only an explicit decision changes the policy on a replacement turn."""
    # Keep English word boundaries, but ignore spacing between Chinese words.
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", message)
    decisions = [(m.start(), allowed) for rule, allowed in ((_REJECT, False), (_ACCEPT, True))
                 for m in rule.finditer(text)]
    return max(decisions, default=(-1, previous))[1]
