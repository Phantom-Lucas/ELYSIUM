"""Check staged public sources and build an archive without local data or credentials."""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PRIVATE_DIRS = {".git", ".tools", ".venv", "venv", "runtime", "release", "ref", "node_modules",
                "dist", "build", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
                ".hypothesis", ".tox", ".nox", ".cache", ".vite", ".idea", ".vscode",
                "test-results", "coverage", "htmlcov"}
PRIVATE_SUFFIXES = {".dump", ".backup", ".bak", ".db", ".sqlite", ".sqlite3", ".log", ".pem",
                    ".key", ".p12", ".pfx", ".pyc", ".swp", ".swo", ".tmp", ".temp"}
LOCAL_DOCUMENTS = {"docs/ELYSIUM_首版实现设计.md", "docs/ELYSIUM_首版实现设计.html", "docs/实现与验证.md"}
PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "GitHub credential": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,})\b"),
    "API credential": re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{30,}\b"),
    "AWS access key": re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    "personal Windows path": re.compile(r"\b[A-Z]:[\\/]Users[\\/][A-Za-z0-9_.-]+", re.I),
    "student identifier": re.compile(r"\b245\d{4}\b"),
}


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def local_secrets():
    """Compare against local settings without printing or copying their contents."""
    values = set()
    paths = [ROOT / ".env", ROOT / ".env.real"]
    paths.extend((ROOT / ".tools").glob("before*/.env*"))
    for path in paths:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip().strip("\"'")
            if key == "DATABASE_URL":
                value = urlsplit(value).password or ""
            elif key not in {"SESSION_SECRET", "POSTGRES_PASSWORD", "STEAM_WEB_API_KEY"}:
                continue
            if len(value) >= 12 and not value.startswith("replace-"):
                values.add(value)
    return values


def check_files(names):
    problems = []
    secrets = local_secrets()
    for name in names:
        path = Path(name)
        source = ROOT / path
        if path.is_absolute() or ".." in path.parts or not source.resolve().is_relative_to(ROOT):
            problems.append((name, "path outside source tree"))
            continue
        if (any(part.lower() in PRIVATE_DIRS or part.endswith(".egg-info") for part in path.parts)
            or path.suffix.lower() in PRIVATE_SUFFIXES
            or path.as_posix() in LOCAL_DOCUMENTS
            or source.name.startswith(".env") and source.name != ".env.example"):
            problems.append((name, "private file must not be staged"))
            continue
        if source.is_symlink() or not source.is_file():
            problems.append((name, "missing source or symbolic link"))
            continue
        try:
            text = source.read_text(encoding="utf-8")
        except UnicodeError:
            continue
        for label, pattern in PATTERNS.items():
            if pattern.search(text):
                problems.append((name, label))
        if any(value in text for value in secrets):
            problems.append((name, "contains a credential from local configuration"))
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--output", default="release/ELYSIUM-source.zip")
    args = parser.parse_args()
    try:
        names = sorted(name for name in git("ls-files", "--cached", "-z").decode("utf-8").split("\0") if name)
    except subprocess.CalledProcessError:
        parser.error("Initialize a Git repository and stage the public source files first.")
    if not names:
        parser.error("No staged source files found.")
    problems = check_files(names)
    if problems:
        for name, reason in problems:
            print(f"BLOCKED {name}: {reason}")
        return 1
    # Package the reviewed working files only when they match the staging area.
    if git("diff", "--name-only", "-z"):
        parser.error("Stage the latest source changes before preparing the release.")
    if args.check_only:
        print(f"Public source check passed: {len(names)} files; local data and credentials excluded.")
        return 0
    output = (ROOT / args.output).resolve()
    if not output.is_relative_to(ROOT / "release") or output.suffix != ".zip":
        parser.error("The archive must be a .zip file inside release/.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in names:
            entry = zipfile.ZipInfo("ELYSIUM/" + Path(name).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, (ROOT / name).read_bytes())
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".zip.sha256").write_text(f"{checksum}  {output.name}\n", encoding="ascii")
    print(f"Prepared {output.relative_to(ROOT).as_posix()}: {len(names)} public files, {output.stat().st_size} bytes.")
    print(f"SHA256 {checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
