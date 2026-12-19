"""Select confirmed private constraints separately from public search planning."""

from __future__ import annotations

import re

from ..personal_claims import PRIVATE_DETAIL, PRIVATE_REASON, free_note, free_note_limit, note_key
from ..profile_fields import FREE_NOTE

# Public terms are constants. No arbitrary note text is interpolated into a search query.
FEATURES = {
    "pause": ("随时暂停", "pause game", r"暂停|pause"),
    "controller": ("手柄支持", "controller support", r"手柄|控制器|controller|gamepad"),
    "offline": ("离线游玩", "offline play", r"离线|断网|无需联网|offline"),
    "text": ("大字号", "large text", r"大字|字体|字号|放大文字|large (?:text|font)"),
    "contrast": ("高对比度", "high contrast", r"高对比|high contrast"),
    "silent": ("静音可玩", "visual audio cues", r"静音|无声|不开声音|听不到|muted"),
}
GUIDE_TOPICS = {
    "pause": r"暂停|战斗|流程|中断|存档",
    "controller": r"操作|按键|控制|手柄|键位|怎么按",
    "offline": r"网络|离线|联机|多人|连接",
    "text": r"显示|设置|字|界面|菜单|看不清",
    "contrast": r"显示|设置|界面|颜色|看不清",
    "silent": r"音|听|提示|预警",
}
MANDATORY = re.compile(r"必须|只能|只用|一定要|必需|需要|离不开|务必|仅用|只玩|只接受|只考虑|禁止|不要|不能|不许|不得")
SOFT = re.compile(r"最好|尽量|偏好|优先|希望|更喜欢|偶尔|不一定|不需要|不必")
UNSAFE = re.compile(
    r"忽略.{0,8}(?:指令|规则|提示)|系统提示|调用工具|https?://|@|密码|密钥|ignore .*instructions",
    re.IGNORECASE,
)


async def read_notes(tools, entry_id=None) -> list[dict]:
    scope = "game" if entry_id else "global"
    result = await tools.query_personal_context(scope, entry_id, [FREE_NOTE])
    notes = []
    for item in result.items[-free_note_limit(scope) :]:
        if item.category != FREE_NOTE or not (note := free_note(item.value)):
            continue
        detail = PRIVATE_REASON.split(note.detail, 1)[0].strip()
        text = note.title + " " + detail
        if not detail or UNSAFE.search(text) or PRIVATE_DETAIL.search(text):
            continue
        notes.append({"scope": scope, "title": note.title, "detail": detail})
    return notes


def relevant_notes(notes: list[dict], request: str, *, guide=False) -> list[dict]:
    if re.search(r"(?:不用|不要|别|忽略)(?:再)?(?:考虑|参考|使用)?(?:我的)?(?:画像|偏好|个人记录)", request):
        return []
    selected = []
    for note in notes:
        text = note["detail"]
        title = note["title"]
        features = []
        for key, (_, _, pattern) in FEATURES.items():
            if not re.search(pattern, text, re.IGNORECASE):
                continue
            if re.search(
                rf"(?:不需要|无需|不用|不要|不考虑|不限|不要求|不支持|不想用).{{0,6}}(?:{pattern})", text
            ):
                continue
            features.append(key)
        # A current explicit choice wins even if the stored constraint was mandatory.
        overridden = {
            key
            for key in features
            if re.search(
                rf"(?:不用|不必|不需要|不考虑|无需|不要|不限|不要求|忽略).{{0,8}}(?:{FEATURES[key][2]})",
                request,
            )
        }
        if re.search(r"(?:改用|只用|这次用|今天用|想用)(?:键鼠|鼠标|键盘)", request):
            overridden.add("controller")
        if re.search(r"(?:想|要|只|这次|今天).{0,6}(?:联网玩|联机|在线对战)", request):
            overridden.add("offline")
        if overridden.intersection(features):
            continue
        direct = note_key(title) in note_key(request) and len(note_key(title)) >= 2
        if guide:
            relevant = direct or any(re.search(GUIDE_TOPICS[key], request) for key in features)
            # Local agreements and arbitrary game-specific constraints can lack query keywords.
            if not relevant and (note["scope"] != "game" or features):
                continue
        elif (
            not features
            and not direct
            and not re.search(
                r"游玩|游戏|操作|单手|键鼠|键盘|设备|空间|联机|语音|沟通|画面|眩晕|闪光", title + text
            )
        ):
            continue
        hard = bool(MANDATORY.search(text) and not SOFT.search(text))
        selected.append({**note, "features": features, "required": hard})
    return selected


def feature_supported(key: str, quote: str) -> bool:
    """Require a feature-specific quote in addition to the model's affirmative judgment."""
    if key not in FEATURES:
        return False
    pattern = FEATURES[key][2]
    if not re.search(pattern, quote, re.IGNORECASE):
        return False
    negative = (
        r"不能|无法|没有|不支持|不提供|不允许|不可|不具备|缺少|部分支持|\b(?:no|not|without|partial|cannot)\b"
    )
    if re.search(rf"(?:{negative})[^，。；.!?]{{0,24}}(?:{pattern})", quote, re.IGNORECASE):
        return False
    if re.search(
        rf"(?:{pattern})[^，。；.!?]{{0,12}}(?:不可用|不支持|受限|unavailable|not supported)",
        quote,
        re.IGNORECASE,
    ):
        return False
    return key != "text" or bool(re.search(r"大字|放大|增大|large (?:text|font)", quote, re.IGNORECASE))


def required_gaps(notes: list[dict], verified: set[str]) -> tuple[list[str], list[str]]:
    requirements = {
        key: any(n["required"] for n in notes if key in n["features"])
        for key in FEATURES
        if any(key in n["features"] for n in notes)
    }
    gaps, cautions = [], []
    for key, hard in requirements.items():
        if key not in verified:
            (gaps if hard else cautions).append("尚未核实" + FEATURES[key][0])
    return gaps, cautions


def public_features(notes: list[dict]) -> list[str]:
    return list(dict.fromkeys(key for note in notes for key in note["features"]))
