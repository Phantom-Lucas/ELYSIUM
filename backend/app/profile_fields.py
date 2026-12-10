"""Preset profile fields and compatibility with records saved under earlier names."""

PREFERENCE = "玩法偏好"
HABIT = "单次游玩时长"
FREQUENCY = "游玩频率"
GUIDE_HELP = "攻略帮助偏好"
PROGRESS = "当前进度"
ENVIRONMENT = "游玩环境"
PLAYSTYLE = "本作玩法倾向"
FREE_NOTE = "自由条目"

GLOBAL_CATEGORIES = [PREFERENCE, HABIT, FREQUENCY, GUIDE_HELP]
GAME_CATEGORIES = ["游玩状态", PROGRESS, "当前目标", ENVIRONMENT, PLAYSTYLE]
PREFERENCE_CATEGORIES = [PREFERENCE, "类型偏好", "游戏偏好", "不喜欢的玩法", "长期偏好"]
LEGACY_CATEGORIES = {"游玩习惯": HABIT, "当前章节": PROGRESS, "游戏版本": ENVIRONMENT,
                     "游戏模式": ENVIRONMENT, "玩法倾向": PLAYSTYLE}
LEGACY_PARTS = {"当前章节": "chapter", "游戏版本": "version", "游戏模式": "mode"}
PROFILE_PARTS = {PROGRESS: {"chapter", "milestone"}, ENVIRONMENT: {"version", "difficulty", "mode", "mods"},
                 GUIDE_HELP: {"help_depth", "spoiler_scope"}}
SINGLE_VALUE_FIELDS = {HABIT, FREQUENCY, PLAYSTYLE, "游玩状态", "当前目标"}
HELP_DEPTHS = {"hint", "detailed", "solution"}
SPOILER_SCOPES = {"current_progress", "current_game", "unrestricted"}


def canonical_category(category: str) -> str:
    return LEGACY_CATEGORIES.get(category, category)


def profile_categories(categories) -> list[str]:
    return [*categories, *(old for old, new in LEGACY_CATEGORIES.items() if new in categories)]


def profile_parts(category: str, value) -> dict[str, str]:
    if isinstance(value, str) and value.strip():
        if category in LEGACY_PARTS:
            return {LEGACY_PARTS[category]: value.strip()}
        if category == PROGRESS:
            return {"milestone": value.strip()}
    if not isinstance(value, dict):
        return {}
    keys = PROFILE_PARTS.get(category, set())
    return {key: text.strip() for key, text in value.items()
            if key in keys and isinstance(text, str) and 1 <= len(text.strip()) <= 300}


def valid_parts(category: str, value) -> bool:
    parts = profile_parts(category, value)
    if not parts or not isinstance(value, dict) or parts.keys() != value.keys():
        return False
    return category != GUIDE_HELP or (
        parts.get("help_depth", "hint") in HELP_DEPTHS
        and parts.get("spoiler_scope", "current_progress") in SPOILER_SCOPES
    )


def combine_profile_values(category, previous_category, previous, value):
    if category not in PROFILE_PARTS:
        return value
    fields = {**profile_parts(previous_category, previous), **profile_parts(category, value)}
    if category == PROGRESS and fields.keys() == {"milestone"}:
        return fields["milestone"]
    return fields or value


def profile_summary(items) -> list[dict]:
    """Project existing entries without changing identities, revisions or history."""
    result = []
    grouped = {}
    single = {}
    for item in items:
        category = canonical_category(item.category)
        if category in SINGLE_VALUE_FIELDS:
            single[category] = item.value
        elif category not in PROFILE_PARTS:
            result.append({"category": category, "value": item.value})
        elif parts := profile_parts(item.category, item.value):
            grouped.setdefault(category, {}).update(parts)
    result.extend({"category": category, "value": value} for category, value in {**single, **grouped}.items())
    return result


def progress_text(value) -> str:
    parts = profile_parts(PROGRESS, value)
    return " · ".join(parts[key] for key in ("chapter", "milestone") if key in parts)


async def guide_defaults(tools, depth, scope):
    if depth and scope:
        return depth, scope
    saved = await tools.query_personal_context("global", None, [GUIDE_HELP])
    values = {key: value for item in saved.items if valid_parts(GUIDE_HELP, item.value)
              for key, value in item.value.items()}
    return depth or values.get("help_depth", "hint"), scope or values.get("spoiler_scope", "current_progress")
