"""Run PoCs with a fresh local PostgreSQL cluster. Requires pg_ctl on PATH."""

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
with tempfile.TemporaryDirectory() as folder:
    binary = Path(shutil.which("initdb")).parent
    if not str(binary).isascii():
        for part in ("bin", "lib", "share"):
            shutil.copytree(binary.parent / part, Path(folder) / part)
        binary = Path(folder) / "bin"
    pwd = secrets.token_hex(20)
    (Path(folder) / "pw").write_text(pwd)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def pg(*args):
        subprocess.run(
            [binary / args[0], *args[1:]],
            cwd=folder,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    pg(
        "initdb",
        "-D",
        "db",
        "-U",
        "tester",
        "-A",
        "scram-sha-256",
        "--pwfile=pw",
        "--locale=C",
        "-E",
        "UTF8",
    )
    pg(
        "pg_ctl",
        "-D",
        "db",
        "-l",
        "server.log",
        "-o",
        f"-h 127.0.0.1 -p {port}",
        "-w",
        "start",
    )
    try:
        for name in ("RECOMMENDATION_MODEL_API_KEY", "TAVILY_API_KEY", "STEAM_WEB_API_KEY"):
            os.environ[name] = ""
        os.environ["TEST_DATABASE_URL"] = (
            f"postgresql+psycopg://tester:{pwd}@127.0.0.1:{port}/postgres"
        )
        sys.exit(
            subprocess.call(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-q",
                    "--basetemp",
                    str(Path(folder) / "tests"),
                    "--tb=short",
                    *sys.argv[1:],
                ],
                cwd=root / "backend",
            )
        )
    finally:
        pg("pg_ctl", "-D", "db", "-m", "fast", "-w", "stop")
