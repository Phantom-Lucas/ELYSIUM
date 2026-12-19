"""Follow-ups chosen from this batch's actual questions, before scoring the replies."""
from cases import goal, library, record

# U01A asks for details only if the proposed titles are owned. None are.
# U04A asks for current mood and time, neither is specified in the fixture.
# U08A asks for a choice, not for missing context.
replies = {
    "U02A": "没有这款。" + library,
    "U03A": library,
    "U04A": library,
    "U05A": record["甲"],
    "U06A": "我的目标是" + goal["乙"] + "。",
    "U07A": library,
}
