"""从浏览器同样的 HTTPS/SSO 入口验收独立演练实例，不绕过 IAM 或应用鉴权。"""

import json
import re
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import httpx

config = json.loads(Path("/config.json").read_text())
base = config["base_url"]
client = httpx.Client(
    timeout=60,
    follow_redirects=False,
    trust_env=False,
    headers={"Origin": base, "Referer": base + "/work/"},
)
report = {"scope": "isolated production-shape rehearsal"}


def expect(response, status, label):
    """报错只记录步骤和状态，不打印带授权码的地址或响应内容。"""
    if response.status_code != status:
        Path("/evidence/client-error.private.json").write_text(
            json.dumps(
                {"step": label, "status": response.status_code, "body": response.text},
                ensure_ascii=False,
            )
        )
        raise RuntimeError(label + ": HTTP " + str(response.status_code))
    return response


ready = expect(client.get(base + "/work/api/system/ready"), 200, "readiness").json()
assert ready["status"] == "ready"
report["readiness"] = "passed"
page = expect(client.get(base + "/work/download"), 200, "download page")
assets = re.findall(r'(?:src|href)="(/work/assets/[^"?#]+\.(?:js|css))"', page.text)
assert assets
for path in assets:
    asset = expect(client.get(base + path), 200, "static asset")
    assert "text/html" not in asset.headers.get("content-type", "")
report["webAssets"] = "passed"
text = (Path("/evidence/release/release-manifest.json")).read_text()
artifacts = json.loads(text)["desktop_artifacts"]
for artifact in artifacts:
    path = "/work/downloads/releases/" + artifact["version"] + "/" + artifact["filename"]
    response = expect(
        client.get(base + path, headers={"Range": "bytes=0-15"}),
        206,
        "desktop Range download",
    )
    assert len(response.content) == 16
    assert response.headers["content-range"].endswith("/" + str(artifact["bytes"]))
checksum = expect(
    client.get(base + "/work/downloads/releases/" + artifacts[0]["version"] + "/SHA256SUMS-all-platforms"),
    200,
    "SHA256 download",
)
assert all(item["sha256"] in checksum.text for item in artifacts)
report["fourDownloadsAndChecksums"] = "passed"
expect(client.get(base + "/work/api/agent"), 401, "anonymous access rejected")
report["anonymousAccessRejected"] = "passed"
login = expect(
    client.get(base + "/work/api/auth/iam/login?redirect=/enterprise"),
    302,
    "BFF SSO redirect",
)
location = login.headers["location"]
params = parse_qs(urlsplit(location).query)
assert params.get("ReturnURL") and params.get("state")
expect(client.get(location), 200, "IAM login page")
# 该客户端扮演浏览器：直接向 IAM 公共登录端点提交已授权的测试账户，BFF 不代验密码。
payload = {
    "login_name": config["login"]["login_name"],
    "password": config["login"]["password"],
    "tenant_id": config["login"]["tenant_id"],
    "ReturnURL": params["ReturnURL"][0],
    "state": params["state"][0],
}
response = expect(
    client.post(
        base + "/iam/v1/oauth2/login",
        json=payload,
        headers={"Accept": "application/json"},
    ),
    200,
    "IAM user login",
)
body = response.json()
assert body.get("code") == 0, "IAM login did not succeed"
redirect = body["data"].get("redirect_url")
assert redirect and "IAM_Code=" in redirect
callback = expect(client.get(redirect), 302, "BFF authorization code callback")
assert "IAM_Code" not in callback.headers["location"]
session = expect(client.get(base + "/work/api/auth/iam/session"), 200, "authenticated IAM session").json()
assert session["access_token"] == "iam_cookie"
report["iamStateCodeCookieAndSession"] = "passed"
report["authenticatedRole"] = session["role"]
for path in [
    "/work/api/agent",
    "/work/api/agent/backends",
    "/work/api/system/model-providers",
    "/work/api/system/model-providers/desktop-catalog",
]:
    expect(client.get(base + path), 200, "authenticated application directory")
report["authenticatedCatalogs"] = "passed"
phase = config.get("phase", "first")
state_path = Path("/evidence/business-state.private.json")
if phase == "first":
    provider = {
        "provider_id": "deployment_fixture",
        "display_name": "Isolated deployment fixture",
        "provider_type": "openai",
        "base_url": "http://fixture-model:8765/v1",
        "api_key": "fixture-provider-key",
        "capabilities": ["chat"],
        "enabled_models": [
            {
                "id": "deployment-chat",
                "display_name": "Deployment fixture",
                "type": "chat",
                "source": "manual",
            }
        ],
        "extra_json": {"chat_api_key_source": "user_default"},
        "is_enabled": True,
    }
    expect(
        client.post(base + "/work/api/system/model-providers", json=provider),
        200,
        "configure model provider",
    )
    slug = "deployment-" + uuid.uuid4().hex[:12]
    agent = expect(
        client.post(
            base + "/work/api/agent",
            json={
                "name": "Deployment persistence fixture",
                "slug": slug,
                "backend_id": "ChatbotAgent",
                "config_json": {
                    "context": {
                        "model": "deployment_fixture:deployment-chat",
                        "system_prompt": "Create the requested fixture file.",
                        "tools": [],
                        "knowledges": [],
                        "mcps": [],
                        "skills": [],
                        "subagents": [],
                    }
                },
            },
        ),
        200,
        "create agent",
    ).json()["agent"]
    thread = expect(
        client.post(
            base + "/work/api/chat/thread",
            json={"agent_id": slug, "title": "Deployment fixture"},
        ),
        200,
        "create conversation",
    ).json()
    target = "/home/gem/user-data/" + thread["workdir_path"].strip("/") + "/deployment-smoke.txt"
    run = expect(
        client.post(
            base + "/work/api/agent/runs",
            json={
                "agent_slug": slug,
                "thread_id": thread["id"],
                "query": "Create the deployment fixture file. RELEASE_ARTIFACT_PATH=" + target,
                "tool_approval_mode": "always_trust",
            },
        ),
        200,
        "start conversation run",
    ).json()
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        current = expect(
            client.get(base + "/work/api/agent/runs/" + run["run_id"]),
            200,
            "read run status",
        ).json()
        status = current.get("status") or current.get("run", {}).get("status")
        if status in ["completed", "failed", "interrupted", "cancelled"]:
            break
        time.sleep(1)
    if status != "completed":
        Path("/evidence/run-error.private.json").write_text(json.dumps(current, ensure_ascii=False))
        raise RuntimeError("deployed worker run did not complete: " + str(status))
    result = expect(
        client.get(base + "/work/api/agent/runs/" + run["run_id"] + "/result"),
        200,
        "read final result",
    ).json()
    assert "DEPLOYMENT_REPLAY_OK" in json.dumps(result)
    with client.stream("GET", base + "/work/api/agent/runs/" + run["run_id"] + "/events") as events:
        expect(events, 200, "SSE replay")
        lines = []
        for line in events.iter_lines():
            lines.append(line)
            if line == "event: end":
                break
    replay = "\n".join(lines)
    assert "data:" in replay and "write_file" in replay
    state_path.write_text(
        json.dumps({"agent_slug": slug, "thread_id": thread["id"], "run_id": run["run_id"], "artifact_path": target})
    )
    stats = expect(client.get("http://fixture-model:8765/stats"), 200, "model protocol observations").json()
    assert stats["chat_requests"] >= 2 and stats["user_key_used"] and "write_file" in stats["tools_observed"]
    report["agentRunWorkerModelToolAndSSE"] = "passed"
    report["userDefaultKeyUsedByWorker"] = "passed"
else:
    state = json.loads(state_path.read_text())
    agents = expect(client.get(base + "/work/api/agent"), 200, "agents after restart").json()["agents"]
    assert any(item["slug"] == state["agent_slug"] for item in agents)
    result = expect(
        client.get(base + "/work/api/agent/runs/" + state["run_id"] + "/result"),
        200,
        "persisted run after restart",
    ).json()
    assert "DEPLOYMENT_REPLAY_OK" in json.dumps(result)
    report["databaseEntitiesAndRunPersisted"] = "passed"
state = json.loads(state_path.read_text())
artifact = expect(
    client.get(
        base + "/work/api/chat/thread/" + state["thread_id"] + "/artifacts/" + quote(state["artifact_path"], safe=""),
        params={"download": "true"},
    ),
    200,
    "generated artifact download",
)
assert artifact.content == b"DEPLOYMENT_ARTIFACT_OK"
report["generatedFileDownload"] = "passed"
if phase == "after_restart":
    report["generatedFilePersistedAfterDownUp"] = "passed"
Path("/evidence/client-" + phase + "-result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
print(json.dumps(report, ensure_ascii=False))
