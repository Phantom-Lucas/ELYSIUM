"""Capture the installed production dependency closure after validation."""

from importlib.metadata import distribution
from pathlib import Path
from packaging.requirements import Requirement

resolved = {}
seen = set()


def visit(requirement):
    item = Requirement(requirement)
    if item.marker and not item.marker.evaluate({"extra": ""}):
        return
    key = (item.name.casefold(), tuple(sorted(item.extras)))
    if key in seen:
        return
    seen.add(key)
    installed = distribution(item.name)
    resolved[installed.metadata["Name"]] = installed.version
    for dependency in installed.requires or []:
        nested = Requirement(dependency)
        if nested.marker is None or any(
            nested.marker.evaluate({"extra": extra}) for extra in item.extras | {""}
        ):
            nested.marker = None
            visit(str(nested))


for requirement in distribution("elysium-api").requires:
    visit(requirement)
destination = Path(__file__).resolve().parents[1] / "backend" / "requirements.lock"
destination.write_text(
    "# Validated production dependency versions\n"
    + "\n".join(f"{name}=={version}" for name, version in sorted(resolved.items()))
    + "\n",
    encoding="utf-8",
)
print(f"Locked {len(resolved)} production packages")
