"""隔离 Redis 与回环 HTTP IAM 验证单飞、提交中断及原子回写。"""

import asyncio
import json
import os
import socket
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
import pytest_asyncio
from fastapi import HTTPException
from redis.asyncio import Redis
from yuxi.services import iam_service as iam

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本模块仅使用自建 HTTP 服务及随机 Redis 键，由本地 fixture 独占清理。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本模块不连接业务 PostgreSQL，避免继承环境中的部署库配置。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本模块不创建知识库，禁止继承凭据触发远端测试资源清理。"""
    yield


@pytest_asyncio.fixture
async def refresh_environment(monkeypatch):
    """每个测试独占随机会话键和 IAM HTTP 服务，不访问部署环境。"""
    url = os.environ.get("IAM_TEST_REDIS_URL")
    if not url:
        pytest.skip("IAM refresh integration requires an isolated IAM_TEST_REDIS_URL")
    first = Redis.from_url(url, decode_responses=True)
    second = Redis.from_url(url, decode_responses=True)
    context = {
        "user_id": "22222222-2222-4222-8222-222222222222",
        "tenant_id": "11111111-1111-4111-8111-111111111111",
        "emp_id": "test-employee",
        "emp_name": "测试员工",
        "user_status": 1,
        "plat_admin": 0,
        "plat_tenant_admin": 0,
    }
    started = threading.Event()
    release = threading.Event()
    evidence = SimpleNamespace(consumed=set(), reuse=0, mode="success", introspected=[], forms=[])

    class Handler(BaseHTTPRequestHandler):
        """模拟 IAM enforce，一次消费旧 refresh，复用即标记 grant 吊销。"""

        def do_POST(self):
            form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            if self.path == "/oauth2/token":
                assert self.headers["Authorization"] == "Basic d29yazp0ZXN0LXNlY3JldA=="
                assert set(form) == {"grant_type", "refresh_token"}
                evidence.forms.append(form)
                token = form["refresh_token"][0]
                if token in evidence.consumed:
                    evidence.reuse += 1
                    self.respond(400, {"code": 40101, "error": "invalid_grant"})
                    return
                evidence.consumed.add(token)
                started.set()
                if not release.wait(10):
                    self.respond(500, {})
                    return
                if evidence.mode == "drop":
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                data = dict(context, access_token="new-access", refresh_token="new-refresh", expires_in=1800)
                if evidence.mode == "malformed":
                    data.pop("refresh_token")
                if evidence.mode == "unchanged":
                    data["refresh_token"] = token
                self.respond(200, {"code": 0, "data": data})
            elif self.path == "/oauth2/introspect":
                evidence.introspected.append(form["token"][0])
                self.respond(200, {"code": 0, "data": dict(context, active=True)})
            else:
                self.respond(404, {})

        def do_GET(self):
            self.respond(200, {"code": 0, "data": {"allowed": True}})

        def respond(self, status, body):
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                # 取消测试故意在 IAM 已消费后断开客户端连接。
                pass

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    config = iam.IAMConfig(
        base_url=f"http://127.0.0.1:{server.server_port}",
        client_id="work",
        client_secret="test-secret",
        tenant_id=context["tenant_id"],
        subsystem_code="1014",
        timeout_seconds=5,
    )
    sid = "enforce-test-" + uuid.uuid4().hex
    key = "iam:session:" + sid
    lock_key = "iam:refresh:" + sid
    old = iam.session_from_tokens(dict(context, access_token="old", refresh_token="old-refresh", expires_in=1), config)
    old.expires_at = 0
    await first.set(key, old.to_redis_json(), ex=600)
    client_number = 0

    async def client():
        nonlocal client_number
        client_number += 1
        return first if client_number % 2 else second

    monkeypatch.setattr(iam, "get_async_redis_client", client)
    try:
        yield SimpleNamespace(
            redis=first,
            other=second,
            config=config,
            sid=sid,
            key=key,
            lock_key=lock_key,
            started=started,
            release=release,
            evidence=evidence,
            old=old.to_redis_json(),
            context=context,
        )
    finally:
        release.set()
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        thread.join(timeout=5)
        await first.delete(key, lock_key)
        await first.aclose()
        await second.aclose()


async def test_two_clients_share_one_rotation_and_preserve_session_deadline(refresh_environment, monkeypatch):
    env = refresh_environment
    deadline = await env.redis.pexpiretime(env.key)
    waiting = asyncio.Event()
    original_lock = env.other.lock

    def observed_lock(name, **kwargs):
        waiting.set()
        return original_lock(name, **kwargs)

    monkeypatch.setattr(env.other, "lock", observed_lock)
    first = asyncio.create_task(iam.get_iam_identity(env.sid, env.config))
    second = None
    try:
        assert await asyncio.to_thread(env.started.wait, 5)
        second = asyncio.create_task(iam.get_iam_identity(env.sid, env.config))
        await asyncio.wait_for(waiting.wait(), 5)
        env.release.set()
        results = await asyncio.gather(first, second)
        assert all(str(result.user_id) == env.context["user_id"] for result in results)
        stored = json.loads(await env.redis.get(env.key))
        assert stored["refresh_token"] == "new-refresh" and stored["refresh_pending"] is False
        assert await env.redis.pexpiretime(env.key) == deadline
        assert env.evidence.introspected == ["new-access", "new-access"]
        assert len(env.evidence.forms) == 1 and env.evidence.reuse == 0
    finally:
        env.release.set()
        tasks = [task for task in (first, second) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("mode", ["drop", "cancel", "malformed", "unchanged"])
async def test_consumed_refresh_is_not_replayed_after_interruption(refresh_environment, mode):
    env = refresh_environment
    env.evidence.mode = mode
    task = asyncio.create_task(iam.get_iam_identity(env.sid, env.config))
    try:
        assert await asyncio.to_thread(env.started.wait, 5)
        if mode == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            env.release.set()
            with pytest.raises(HTTPException):
                await task
        with pytest.raises(HTTPException) as error:
            await iam.get_iam_identity(env.sid, env.config)
        assert error.value.status_code == 401
        assert json.loads(await env.redis.get(env.key))["refresh_pending"] is True
        assert len(env.evidence.forms) == 1 and env.evidence.reuse == 0
        assert env.evidence.introspected == []
    finally:
        env.release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_expired_lock_cannot_replay_or_release_successor_lock(refresh_environment):
    env = refresh_environment
    task = asyncio.create_task(iam.get_iam_identity(env.sid, env.config))
    try:
        assert await asyncio.to_thread(env.started.wait, 5)
        await env.other.pexpire(env.lock_key, 1)
        async with asyncio.timeout(5):
            while await env.other.exists(env.lock_key):
                await asyncio.sleep(0.005)
        with pytest.raises(HTTPException) as error:
            await iam.get_iam_identity(env.sid, env.config)
        assert error.value.status_code == 401
        assert await env.other.set(env.lock_key, "successor", ex=30, nx=True)
        env.release.set()
        with pytest.raises(HTTPException) as lost_lock:
            await task
        assert lost_lock.value.status_code == 503
        assert await env.other.get(env.lock_key) == "successor"
        assert json.loads(await env.other.get(env.key))["refresh_token"] == "new-refresh"
        assert len(env.evidence.forms) == 1 and env.evidence.reuse == 0
    finally:
        env.release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("change", ["rotate", "delete"])
async def test_late_rotation_cannot_overwrite_newer_or_deleted_session(refresh_environment, change):
    env = refresh_environment
    task = asyncio.create_task(iam.get_iam_identity(env.sid, env.config))
    try:
        assert await asyncio.to_thread(env.started.wait, 5)
        replacement = None
        if change == "delete":
            await env.other.delete(env.key)
        else:
            replacement = iam.session_from_tokens(
                dict(env.context, access_token="other-access", refresh_token="other-refresh", expires_in=1800),
                env.config,
            ).to_redis_json()
            await env.other.set(env.key, replacement, ex=600)
        env.release.set()
        with pytest.raises(HTTPException) as error:
            await task
        assert error.value.status_code == 503
        assert await env.other.get(env.key) == replacement
        assert env.evidence.introspected == [] and env.evidence.reuse == 0
    finally:
        env.release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
