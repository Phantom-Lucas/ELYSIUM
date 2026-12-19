"""Start the pinned local model for X04/X07/X10 and stop it after the isolated tests."""

import hashlib
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / ".tools" / "poc67-model"
MODEL = TOOLS / "qwen.gguf"
EXPECTED = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"


def run():
    with MODEL.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != EXPECTED:
            raise ValueError("Expected Qwen2.5-1.5B-Instruct Q4_K_M")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "POC_MODEL_PORT": str(port), "PYTHONIOENCODING": "utf-8"}
    args = [
        TOOLS / "llama" / "llama-server.exe",
        "-m",
        MODEL.name,
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        "4096",
        "-t",
        "4",
        "-ngl",
        "0",
        "--no-webui",
    ]
    server = subprocess.Popen(
        args, cwd=TOOLS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        with httpx.Client(trust_env=False, timeout=2) as client:
            for _ in range(120):
                if server.poll() is not None:
                    raise RuntimeError("Local model exited during startup")
                try:
                    if client.get(f"http://127.0.0.1:{port}/health").is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
            else:
                raise TimeoutError("Model startup")
        return subprocess.call(
            [
                sys.executable,
                Path(__file__).with_name("local.py"),
                "tests/poc67_local_model.py",
                "-s",
                *sys.argv[1:],
            ],
            cwd=ROOT,
            env=env,
        )
    finally:
        server.terminate()
        server.wait(timeout=15)


if __name__ == "__main__":
    sys.exit(run())
