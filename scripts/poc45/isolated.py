"""Create a disposable, password-protected PostgreSQL instance with memory-only data."""

import os
import secrets
import subprocess
import sys
import time

from common import OUT, ROOT


def docker(*args, **kwargs):
    return subprocess.check_output(["docker", *args], text=True, **kwargs).strip()


def main():
    password = secrets.token_hex(24)
    container = docker(
        "run",
        "--rm",
        "-d",
        "--pull=never",
        "--tmpfs",
        "/var/lib/postgresql/data",
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_DB=poc45_test",
        "-e",
        "POSTGRES_PASSWORD",
        "postgres:17-alpine",
        env={**os.environ, "POSTGRES_PASSWORD": password},
    )
    try:
        port = docker("port", container, "5432/tcp").removeprefix("127.0.0.1:")
        assert port.isdigit()
        for _ in range(45):
            if (
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        container,
                        "pg_isready",
                        "-h",
                        "127.0.0.1",
                        "-U",
                        "postgres",
                        "-d",
                        "poc45_test",
                    ],
                    check=False,
                    stdout=subprocess.DEVNULL,
                ).returncode
                == 0
            ):
                break
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL not ready")
        print(docker("exec", container, "postgres", "--version"), flush=True)
        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(str(ROOT / p) for p in ("backend", "scripts/poc45")),
            "TEST_DATABASE_URL": f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/poc45_test",
            "AGENT_ENGINE": "workflow",
            "RECOMMENDATION_MODEL_API_KEY": "",
            "TAVILY_API_KEY": "",
            "STEAM_WEB_API_KEY": "",
            "LANGSMITH_TRACING": "false",
            "LANGCHAIN_TRACING_V2": "false",
        }
        env["DATABASE_URL"] = env["TEST_DATABASE_URL"]
        args = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-ra",
            "--tb=short",
            "-p",
            "no:cacheprovider",
            "-c",
            str(ROOT / "backend/pyproject.toml"),
            str(ROOT / "scripts/poc45/replay.py"),
            "--junitxml",
            "tests.xml",
        ]
        if sys.argv[1:] in (["--phase1"], ["--phase2"], ["--pairs"], ["--cards"], ["--check"], ["--final"]):
            mode = sys.argv[1][2:]
            if OUT.name == "baseline":
                raise ValueError("Select a separate POC45_RUN")
            env["POC45_PHASE"] = mode
            env["PYTHONPATH"] += os.pathsep + str(ROOT / "scripts")
            args.pop(args.index(str(ROOT / "scripts/poc45/replay.py")))
            if mode in ("pairs", "cards"):
                args.extend([str(ROOT / "scripts/poc45/pairs.py"), "-x"])
            elif mode in ("check", "final"):
                if mode == "final":
                    args.append(str(ROOT / "scripts/poc45/replay.py") + "::test_profile")
                args.append(str(ROOT / "backend/tests"))
            else:
                args.append(str(ROOT / "scripts/poc45/replay.py") + "::test_profile")
                args.extend(str(ROOT / f"backend/tests/test_{name}.py") for name in (
                    "profile_pipeline", "conversation_profiles", "personal_records", "tool_agent",
                    "tasks_and_privacy", "agent_policy", "workflow_intelligence", "guide", "recommendation",
                ))
        elif sys.argv[1:] == ["--full"]:
            args.extend(
                str(ROOT / f"backend/tests/test_{test}.py")
                for test in ["conversation_profiles", "personal_records"]
            )
        elif sys.argv[1:] == ["--smoke"]:
            args.extend(["-k", "P03 or P06 or P22"])
        else:
            raise ValueError("Choose --smoke or --full")
        result = subprocess.run(
            args,
            cwd=OUT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf8",
            errors="replace",
            check=False,
        )
        print(result.stdout.replace(password, "***"))
        return result.returncode
    finally:
        docker("stop", "--time", "3", container)


if __name__ == "__main__":
    sys.exit(main())
