import csv
import hashlib
import json
import os
import platform
import subprocess
from datetime import datetime, timedelta, timezone
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "docs/PoC实验设计"
OUT = ROOT / "runtime/poc45" / os.getenv("POC45_RUN", "baseline")
if (ROOT / "runtime/poc45").resolve() not in OUT.resolve().parents:
    raise ValueError("Invalid output directory")
OUT.mkdir(parents=True, exist_ok=True)
CARDS = DESIGN / "对话交接/04-画像提取输入.jsonl"
CASES = [json.loads(x) for x in CARDS.read_text(encoding="utf-8-sig").splitlines()]


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def table(name):
    with (DESIGN / "记录表" / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def export(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def fingerprints():
    paths = [
        *sorted((ROOT / "backend/app").rglob("*.py")),
        ROOT / "scripts/poc123/meter.py",
        *sorted((ROOT / "backend/tests").glob("*.py")),
        CARDS,
        *[DESIGN / "记录表" / name for name in ("04-画像提取.csv", "05-画像结构.csv")],
    ]
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


if __name__ == "__main__":
    path = OUT / "环境.json"
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf8"))["sha256"]
        print("changed:", [k for k, v in fingerprints().items() if previous.get(k) != v])
    else:
        save(
            path.name,
            {
                "start": datetime.now(timezone(timedelta(hours=8))).isoformat(),
                "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT).decode().strip(),
                "os": platform.platform(),
                "cpu": platform.processor(),
                "logical": os.cpu_count(),
                "python": platform.python_version(),
                "packages": {
                    p: version(p)
                    for p in ["pytest", "sqlalchemy", "psycopg", "fastapi", "httpx", "langgraph", "pydantic"]
                },
                "sha256": fingerprints(),
            },
        )
