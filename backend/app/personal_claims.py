"""Identify explicit player statements and interpret the corresponding stored values."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .library_analysis import TAG_ALIASES, tags_from
from .profile_fields import (
    ENVIRONMENT,
    FREE_NOTE,
    GAME_CATEGORIES,
    GLOBAL_CATEGORIES,
    GUIDE_HELP,
    HABIT,
    LEGACY_PARTS,
    PLAYSTYLE,
    PREFERENCE,
    PROGRESS,
    canonical_category,
    combine_profile_values,
    profile_parts,
    valid_parts,
)


class FreeNote(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=32)
    detail: str = Field(min_length=1, max_length=240)


def free_note(value) -> FreeNote | None:
    try:
        return FreeNote.model_validate(value)
    except ValidationError:
        return None


def free_note_limit(scope: str) -> int:
    return 3 if scope == "game" else 5


def note_key(value: str) -> str:
    return re.sub(r"[^\w]+", "", value.casefold())

TAG_NAMES = {
    "回合制战斗": "回合制", "回合制策略": "回合制", "即时战略": "即时战略",
    "单机": "单人", "多人联机": "多人", "联机合作": "合作", "类魂": "魂类",
    "rogue-like": "肉鸽", "turn based": "回合制", "turn-based": "回合制",
    "turn-based combat": "回合制", "turn-based strategy": "回合制",
    "souls-like": "魂类", "soulslike": "魂类",
    "管理": "经营", "management": "经营", "management sim": "经营", "management simulation": "经营",
    "business sim": "经营", "colony sim": "殖民地模拟", "colony simulation": "殖民地模拟",
    "殖民地经营": "殖民地模拟", "殖民模拟": "殖民地模拟", "城市营造": "城市建造", "city builder": "城市建造",
    "探险": "探索", "打怪": "战斗", "combat": "战斗",
    "分派任务": "任务分派", "任务分配": "任务分派", "assign jobs": "任务分派",
}
KNOWN_TAGS = set(TAG_ALIASES.values()) | set(TAG_NAMES.values()) | {
    "射击", "第一人称射击", "第三人称射击", "恐怖", "推理", "种田", "经营", "竞速",
    "格斗", "音乐", "节奏", "潜行", "刷宝", "塔防", "体育", "类银河战士恶魔城",
}
TURN_SPECIFIC = re.compile(r"今天|今晚|这次|这回|这把|这局|本轮")
NON_DURABLE = re.compile(
    TURN_SPECIFIC.pattern + r"|暂时|临时|最近|目前只想|有时|偶尔|"
    r"如果|假如|假设|万一|要是|等我|还没|没有|可能|也许|不确定|好像|据说|"
    r"我朋友|别人|另一个存档|新存档|旧存档|另一个角色|另一个号"
)
CONDITIONAL = re.compile(r"如果|假如|假设|万一|要是|等我|我朋友|别人|另[一个]|新存档|旧存档")
OTHER_PLAYER = re.compile(r"我(?:的)?(?:室友|同学|同事|队友|朋友|家人|兄弟|妹妹|姐姐|弟弟|哥哥)")
PRIVATE_REASON = re.compile(r"[，,]\s*(?:方便|便于|因为|由于|为了|以便|这样我|原因是)")
PRIVATE_DETAIL = re.compile(r"家人|父母|孩子|照顾|病情|病史|诊断|手机号|身份证|住址")
PLAYTHROUGH = re.compile(r"(?:我|本人)(?:这局|这次|这把)(?:玩(?:的)?|选(?:择)?(?:的)?|用(?:的)?)?(?:是|为|了)?[\w· -]{1,16}难度")
RETRACTION = re.compile(r"才怪|开玩笑|说错了|说反了|只是(?:在)?举例|其实还?没|并没有")
DO_NOT_RECORD = re.compile(r"(?:别|不要|请勿|不用|不必)(?:再)?(?:记录|记住|存入画像|写进画像)")
PROFILE_FOLLOWUP = re.compile(
    r"(?:^|能|能否|能不能|可以|请|帮我|给我|想|再)\s*(?:推荐|挑.{0,3}款|选.{0,3}款)"
    r"|(?:接下来|下一步|之后).{0,8}(?:怎么|如何|[干做](?:什么|啥))"
)
PREFERENCE_PREFIX = re.compile(
    r"^(?:我|本人)?(?P<habit>一直都?|长期|通常|平时|一般|以后)?"
    r"(?P<stance>明确排斥|绝对不玩|从来不玩|从不玩|不太喜欢|不喜欢|不爱玩|不爱|讨厌|不玩|更喜欢|偏好|最喜欢|喜欢|爱玩|只玩|常玩)\s*"
)
HARD_EXCLUSION = re.compile(r"明确排斥|绝对不玩|(?:永远|以后)都?别推荐")
NEGATIVE_PREFERENCE = {"明确排斥", "绝对不玩", "从来不玩", "从不玩", "不太喜欢", "不喜欢", "不爱玩", "不爱", "讨厌", "不玩"}
HABIT_PATTERN = re.compile(
    r"^(?:我)?(?:通常|一般|平时|习惯)(?:每次|一局|一坐下就)?(?:只)?(?:玩|能玩)"
    r"(?:大约|大概|约)?\s*(?:(\d{1,3})\s*(分钟|小时)|(半小时))(?:左右)?$"
)
HABIT_RANGE = re.compile(
    r"^(?:我)?(?:通常|一般|平时|习惯)?(?:每次|一局)?(?:只)?(?:玩|能玩)?\s*"
    r"(\d{1,3})\s*(分钟|小时)?\s*(?:到|至|[-–—~～])\s*(\d{1,3})\s*(分钟|小时)$"
)
GAME_PATTERNS = (
    ("当前章节", re.compile(r"^(?:我)?(?:现在|目前)?(?:已经?|刚)?(?:打到|玩到|推进到)(第[一二三四五六七八九十百零0-9]+[章节幕关](?:[：: ][\w· -]{1,36})?)$")),
    ("当前进度", re.compile(r"^(?:我)?(?:现在|目前)?(?:已经?|刚刚?)(击败(?:了)?[\w· -]{1,45}|打完(?:了)?[\w· -]{1,45}|解锁(?:了)?[\w· -]{1,45}|进入(?:了)?[\w· -]{1,45}|完成(?:了)?[\w· -]{1,45}|到达(?:了)?[\w· -]{1,45})$")),
    ("当前目标", re.compile(r"^(?:我)?(?:当前目标是|现在的目标是|接下来的目标是|我?的目标是)\s*([\w· -]{1,48})$")),
)
PLAY_STATUS = {
    "已通关": "已通关", "已经通关": "已通关", "通关了": "已通关", "已经通关了": "已通关",
    "已搁置": "已搁置", "搁置了": "已搁置", "弃坑": "弃坑", "弃坑了": "弃坑",
    "未开始": "未开始", "游玩中": "游玩中", "正在玩": "游玩中", "开始玩了": "游玩中",
}
UNCERTAIN_TAIL = re.compile(r"是不是|了吗$|了没$|对吗$|吗$|么$|如何|怎么|能不能|但|还是|或者|可能|应该|大概|行不行")
LOCAL_PLAYSTYLE = re.compile(r"^(?:我)?在?这(?:款|个)游戏(?:里|中)(?:我)?")
REMOVE_VERBS = r"(?:删除|删掉|移除|忘掉|忘记|别再记|不要再记|清除)"
REMOVE_REQUEST = re.compile(rf"^(?:(?:请|麻烦|帮我|你|我想|我要)\s*)*(?:{REMOVE_VERBS}|把.+{REMOVE_VERBS})")
QUOTED_TEXT = re.compile(r'"[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』')


@dataclass(frozen=True)
class PersonalClaim:
    category: str
    value: str | dict[str, str]
    quote: str
    tag: str | None = None
    review_only: bool = False
    remove: bool = False
    note_match: MatchedNote | None = None
    remove_part: str | None = None


class NoteMatch(BaseModel):
    note: int = Field(ge=1)
    candidate: int = Field(ge=1)
    action: Literal["merge", "replace_at_capacity"]
    detail: str = Field(default="", max_length=240)


class MatchedNote(BaseModel):
    item_id: str
    revision: int
    action: Literal["merge", "replace_at_capacity"]
    detail: str = ""


class ProfileObservation(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    value: str | dict[str, str] = ""
    quote: str = Field(min_length=4, max_length=320)
    intent: Literal["upsert", "remove"] = "upsert"
    title: str = Field(default="", max_length=32)


class ReviewedProfileObservation(ProfileObservation):
    note_match: MatchedNote | None = None


def observation_statement(sentence: str, quote: str) -> str:
    """Separate a factual prefix from a subsequent recommendation or guidance request."""
    quote_end = sentence.index(quote) + len(quote.rstrip("，, \t"))
    clause_end, *following = re.split(r"[，,]", sentence[quote_end:], maxsplit=2)
    # Drop a separate temporary request, never a qualification preceding the quote.
    if (following and re.match(r"^\s*(?:但是?|不过|而)?(?:今天|今晚|这次|本轮)", following[0])
            and not re.search(r"[?？]|是不是|还是|吗[。！]?$", sentence[quote_end:])):
        return sentence[: quote_end + len(clause_end)].strip()
    if len(following) == 2 and TURN_SPECIFIC.search(following[0]):
        following = following[1:]
    if following and PROFILE_FOLLOWUP.search(following[0].strip()):
        return sentence[: quote_end + len(clause_end)].strip()
    return sentence


def reviewed_claims(message: str, kind: str, observations: object) -> list[PersonalClaim]:
    """Add semantic observations with direct provenance and mandatory review."""
    literal_claims = claims_from_message(message, kind)
    if not isinstance(observations, list):
        return literal_claims
    allowed = {*GLOBAL_CATEGORIES, FREE_NOTE} if kind == "recommendation" else {*GAME_CATEGORIES, GUIDE_HELP, FREE_NOTE}
    selected = {(claim.category, claim.tag): claim for claim in literal_claims}
    literal_categories = {claim.category for claim in literal_claims}
    ambiguous = set()
    for raw in observations[:8]:
        try:
            item = ReviewedProfileObservation.model_validate(raw)
        except ValidationError:
            continue
        quote = item.quote.strip()
        category = canonical_category(item.category)
        value = item.value.strip() if isinstance(item.value, str) else item.value
        if isinstance(value, str) and len(value) > 240:
            continue
        sentence = next((part.strip() for part in re.findall(r"[^。！？!?；;\n]+[。！？!?]?", message)
                         if quote and quote in part), "")
        if not sentence or category not in allowed or RETRACTION.search(sentence) or OTHER_PLAYER.search(sentence):
            continue
        # Keep earlier qualifications and check the whole sentence for retractions or quoted speech.
        statement = observation_statement(sentence, quote) if item.intent == "upsert" else sentence
        if (category == ENVIRONMENT and item.intent == "upsert" and isinstance(value, dict)
                and value.keys() == {"difficulty"} and PLAYTHROUGH.search(quote)
                and not re.search(r"想|准备|打算|计划|尝试|换成|试试|不是|不玩|别的存档|将要|要玩|要选|会玩|不选|没选", statement)):
            # Only an asserted environment of this playthrough, still subject to mandatory review.
            statement = re.sub(r"这局|这次|这把", "", statement, count=1)
        if (
            statement.rstrip("。！!").endswith(("?", "？", "吗", "么", "如何", "该怎么办"))
            or NON_DURABLE.search(statement)
        ):
            continue
        if item.intent == "remove":
            if (
                not isinstance(value, str) or not REMOVE_REQUEST.search(QUOTED_TEXT.sub("", quote))
                or (value and value not in quote)
                or (not value and category not in quote and item.category not in quote)
                or (category == FREE_NOTE and not value)
            ):
                continue
            tags = canonical_tags(value) if category == PREFERENCE else []
            if category == PREFERENCE and len(tags) != 1:
                continue
            key = (category, tags[0] if tags else note_key(value) if category == FREE_NOTE else None)
            if key in selected:
                ambiguous.add(key)
                continue
            selected[key] = PersonalClaim(category, value, quote, tags[0] if tags else None,
                                          review_only=True, remove=True, remove_part=LEGACY_PARTS.get(item.category))
            continue
        if (DO_NOT_RECORD.search(sentence) or REMOVE_REQUEST.search(sentence) or re.search(r'["“”「」『』]', sentence)
                or not re.search(r"我|本人", statement[:100])):
            continue
        if not value or isinstance(value, str) and value in {"未说明", "未知", "不确定", "未提供", "无", "不详", "暂无"}:
            continue
        if category == FREE_NOTE:
            if not isinstance(value, str):
                continue
            quote = PRIVATE_REASON.split(quote, 1)[0].strip()
            value = PRIVATE_REASON.split(value, 1)[0].strip()
            if len(quote) < 4 or PRIVATE_DETAIL.search(item.title + value + quote):
                continue
            if item.note_match and PRIVATE_DETAIL.search(item.note_match.detail):
                continue
            note = free_note({"title": item.title, "detail": value})
            if not note or not re.search(r"记住|以后|长期|一直|通常|平时|习惯|每[次周天晚局]|从[来不]|只会|只能", quote):
                continue
            key = (category, note_key(note.title))
            claim = PersonalClaim(category, note.model_dump(), quote, review_only=True, note_match=item.note_match)
            if key in selected and selected[key].value != claim.value:
                ambiguous.add(key)
            selected[key] = claim
            continue
        if category in {PROGRESS, ENVIRONMENT, GUIDE_HELP}:
            if item.category in LEGACY_PARTS:
                value = profile_parts(item.category, value)
            if isinstance(value, dict) and not valid_parts(category, value):
                continue
            if category == ENVIRONMENT and (
                not isinstance(value, dict) or any(text not in quote for text in value.values())
            ):
                continue
            if category == GUIDE_HELP and (
                not isinstance(value, dict) or not re.search(r"以后|默认|通常|一直|平时|每次|记住", quote)
            ):
                continue
            key = (category, None)
            if prior := selected.get(key):
                if prior.remove:
                    ambiguous.add(key)
                elif not profile_parts(category, prior.value).keys() & profile_parts(category, value).keys():
                    combined = combine_profile_values(category, category, prior.value, value)
                    selected[key] = PersonalClaim(category, combined, prior.quote + "\n" + quote, review_only=True)
            else:
                selected[key] = PersonalClaim(category, value, quote, review_only=True)
            continue
        if not isinstance(value, str):
            continue
        if category == "游玩状态":
            if status := PLAY_STATUS.get(value):
                value = status
            else:
                progress = next(
                    (claim for claim in extract_clause(value, "guide")
                     if claim.category == PROGRESS), None,
                )
                if not progress:
                    continue
                category, value = progress.category, progress.value
        if category in literal_categories and category != PREFERENCE:
            continue
        tag = None
        if category == HABIT and not habitual_minutes(value):
            continue
        if category == PREFERENCE:
            if not (HARD_EXCLUSION.search(quote)
                    or re.search(r"喜欢|不爱|爱玩|偏[好爱]|讨厌|平常|平时|一向|通常|一直|长期|习惯|记住", statement)):
                continue
            parsed = preference_tags(value)
            if len(parsed) != 1:
                continue
            tag, liked = next(iter(parsed.items()))
            stance = "喜欢" if liked else "明确排斥" if HARD_EXCLUSION.search(quote) else "不喜欢"
            value = f"{stance} {tag}"
        key = (category, tag)
        if key in selected:
            if selected[key].review_only and selected[key].value != value:
                ambiguous.add(key)
            continue
        selected[key] = PersonalClaim(category, value, quote, tag, review_only=True)
    return [claim for key, claim in selected.items() if key not in ambiguous][:8]


def canonical_tags(value) -> list[str]:
    return list(dict.fromkeys(TAG_NAMES.get(tag, tag) for tag in tags_from(value)))


def preference_tags(value, *, negative_default=False) -> dict[str, bool]:
    """Map stored tag values to a direction, including the manual text format."""
    if isinstance(value, list):
        parts = [part for part in value if isinstance(part, str)]
    elif isinstance(value, str):
        if NON_DURABLE.search(value):
            return {}
        parts = re.split(r"[；;。\n]+", value)
    else:
        return {}
    result = {}
    for part in parts:
        liked = not negative_default
        for segment in re.split(r"[,，、]|和|以及|与", part):
            segment = segment.strip()
            prefix = PREFERENCE_PREFIX.match(segment)
            if prefix:
                liked = prefix["stance"] not in NEGATIVE_PREFERENCE
            subject = segment[prefix.end():] if prefix else segment
            subject = re.sub(r"(?:类型|题材|类)?(?:的)?游戏$", "", subject.strip(" 。！!"))
            for tag in canonical_tags(subject):
                result[tag] = liked
    return result


def excluded_preference_tags(value) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {tag for segment in re.split(r"[；;。\n]+", value) if HARD_EXCLUSION.match(segment.strip())
            for tag, liked in preference_tags(segment).items() if not liked}


def habitual_range(value) -> tuple[int, int] | None:
    if isinstance(value, str) and (match := HABIT_RANGE.fullmatch(value.strip())):
        start = int(match[1]) * (60 if (match[2] or match[4]) == "小时" else 1)
        end = int(match[3]) * (60 if match[4] == "小时" else 1)
        if 1 <= start <= end <= 1440:
            return start, end
    if isinstance(value, str) and (match := HABIT_PATTERN.fullmatch(value)):
        minutes = 30 if match[3] else int(match[1]) * (60 if match[2] == "小时" else 1)
        if 1 <= minutes <= 1440:
            return minutes, minutes
    return None


def habitual_minutes(value) -> int | None:
    duration = habitual_range(value)
    return duration[1] if duration else None


def claims_from_message(message: str, kind: str) -> list[PersonalClaim]:
    # Preserve clause text verbatim for review. Ignore questions, quotations and speculative sentences.
    claims: dict[tuple[str, str | None], PersonalClaim] = {}
    ambiguous = set()
    for sentence in re.findall(r"[^。！？!?；;\n]+[！？!?]?", message):
        if (RETRACTION.search(sentence) or DO_NOT_RECORD.search(sentence)
                or REMOVE_REQUEST.search(sentence) or re.search(r"[\"“”「」『』]", sentence)):
            continue
        clauses = re.split(r"[，,]", sentence)
        for part in clauses:
            quote = part.strip()
            if CONDITIONAL.search(quote) or OTHER_PLAYER.search(quote):
                break
            if not quote or NON_DURABLE.search(quote) or UNCERTAIN_TAIL.search(quote) or quote.endswith(("?", "？")):
                continue
            for claim in extract_clause(quote, kind):
                key = (claim.category, claim.tag)
                if (previous := claims.get(key)) and previous.value != claim.value:
                    if claim.category == PROGRESS and not (
                        profile_parts(PROGRESS, previous.value).keys() & profile_parts(PROGRESS, claim.value).keys()
                    ):
                        claims[key] = PersonalClaim(PROGRESS, combine_profile_values(
                            PROGRESS, PROGRESS, previous.value, claim.value,
                        ), previous.quote + "\n" + claim.quote)
                        continue
                    ambiguous.add(key)
                claims[key] = claim
    return [claim for key, claim in claims.items() if key not in ambiguous][:8]


def extract_clause(quote: str, kind: str) -> list[PersonalClaim]:
    statement = re.sub(r"^(?:请)?(?:帮我)?记住[：:\s]*", "", quote)
    if kind == "recommendation":
        if (duration := habitual_range(statement)) and (statement != quote or re.search(r"通常|一般|平时|习惯", statement)):
            first, last = duration
            minutes = str(first) if first == last else f"{first}–{last}"
            return [PersonalClaim(HABIT, f"通常每次玩{minutes}分钟", quote)]
        prefix = PREFERENCE_PREFIX.match(statement)
        if not prefix or (
            prefix["stance"] in {"只玩", "不玩"} and not (prefix["habit"] or statement != quote)
        ):
            return []
        negative = "明确排斥" if HARD_EXCLUSION.search(statement) else "不喜欢"
        return [
            PersonalClaim(PREFERENCE, f"{'喜欢' if liked else negative} {tag}", quote, tag)
            for tag, liked in preference_tags(statement).items() if tag in KNOWN_TAGS
        ]
    if local := LOCAL_PLAYSTYLE.match(statement):
        preference = statement[local.end():]
        if PREFERENCE_PREFIX.match(preference):
            tags = {tag: liked for tag, liked in preference_tags(preference).items() if tag in KNOWN_TAGS}
            if tags:
                value = "；".join(f"{'喜欢' if liked else '不喜欢'} {tag}" for tag, liked in tags.items())
                return [PersonalClaim(PLAYSTYLE, value, quote)]
    status = PLAY_STATUS.get(re.sub(r"^(?:我)?(?:现在|目前)?", "", statement))
    if status:
        return [PersonalClaim("游玩状态", status, quote)]
    for category, pattern in GAME_PATTERNS:
        if match := pattern.fullmatch(statement):
            if category == "当前章节":
                return [PersonalClaim(PROGRESS, {"chapter": match[1]}, quote)]
            value = "已" + match[1].removesuffix("了") if category == "当前进度" else match[1]
            return [PersonalClaim(category, value, quote)]
    return []
