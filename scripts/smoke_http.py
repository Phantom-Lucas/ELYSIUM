"""Exercise only the shared demo account, including on a unified site."""

import argparse
import time
from uuid import uuid4
import httpx

parser = argparse.ArgumentParser()
parser.add_argument("--base-url", default="http://localhost:8000")
args = parser.parse_args()
with httpx.Client(base_url=args.base_url, timeout=15) as client:
    assert client.get("/health/ready").raise_for_status().json()["status"] == "ready"
    assert client.get("/").status_code == 200
    capabilities = client.get("/api/v1/capabilities").raise_for_status().json()
    if capabilities["mode"] not in {"unified", "demo"}:
        raise SystemExit(
            "This smoke test requires the shared demo account"
        )

    def write(method, path, body=None, headers=None):
        csrf = client.get("/api/v1/auth/csrf").raise_for_status().json()["csrf_token"]
        return client.request(
            method,
            "/api/v1" + path,
            json=body,
            headers={"X-CSRF-Token": csrf, **(headers or {})},
        )

    user = write("POST", "/auth/demo").raise_for_status().json()
    assert user["mode"] == "demo", "Smoke checks must never modify a personal account"
    library = client.get("/api/v1/library").raise_for_status().json()
    added = (
        write(
            "POST",
            "/library",
            {"display_name": "HTTP verification " + str(uuid4())[:8]},
        )
        .raise_for_status()
        .json()
    )
    saved = write(
        "PATCH",
        "/library/" + added["id"],
        {"expected_revision": added["revision"], "archived": True},
    )
    saved.raise_for_status()
    assert client.get("/api/v1/personal-info/profile").status_code == 200
    chat = (
        write("POST", "/chat-sessions", {"kind": "recommendation"})
        .raise_for_status()
        .json()
    )
    assert (
        write(
            "POST",
            "/chat-sessions/" + chat["id"] + "/turns",
            {
                "client_request_id": str(uuid4()),
                "message": "smoke test",
                "action": "recommend",
            },
        ).status_code
        == 501
    )
    write("DELETE", "/chat-sessions/" + chat["id"]).raise_for_status()
    before = client.get("/api/v1/library").raise_for_status().json()["total"]
    job = (
        write(
            "POST",
            "/integrations/steam/imports?scenario=timeout",
            headers={"Idempotency-Key": str(uuid4())},
        )
        .raise_for_status()
        .json()
    )
    for _ in range(100):
        result = (
            client.get("/api/v1/integrations/steam/imports/" + job["id"])
            .raise_for_status()
            .json()
        )
        if result["status"] not in {"queued", "running"}:
            break
        time.sleep(0.05)
    assert result["status"] == "failed" and result["error_code"] == "STEAM_TIMEOUT"
    assert client.get("/api/v1/library").raise_for_status().json()["total"] == before
    write("POST", "/auth/logout").raise_for_status()
    assert client.get("/api/v1/me").status_code == 401
    print(
        f"HTTP smoke passed: demo login, {library['total']} games, edit/archive, reserved modules, failed import preservation, logout"
    )
