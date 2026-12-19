from dataclasses import dataclass, field

from ..core import unavailable


class UnimplementedAgent:
    available = False

    def __init__(self, name: str):
        self.name = name

    async def run(self, context, request):
        unavailable(self.name)
        yield  # pragma: no cover - declares the asynchronous iterator contract


class UnimplementedPersonalInfo:
    available = False

    def __getattr__(self, name):
        async def missing(*args, **kwargs):
            unavailable("personal_info")

        return missing


@dataclass
class Providers:
    recommendation: object = field(default_factory=lambda: UnimplementedAgent("recommendation_agent"))
    guide: object = field(default_factory=lambda: UnimplementedAgent("guide_agent"))
    # None selects the application's built-in persistent personal record service.
    personal_info: object | None = None
    outside_recommendation: object | None = None

    def for_turn(self, kind: str, scope: str | None):
        if kind == "guide":
            return self.guide
        if scope == "allow_outside" and self.outside_recommendation is not None:
            return self.outside_recommendation
        return self.recommendation
