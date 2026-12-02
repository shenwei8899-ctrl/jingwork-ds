"""真实 PostgreSQL 下的文件确认、并发和事务释放。"""

import asyncio
import hashlib
import io
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from urllib3.exceptions import MaxRetryError

from test.integration.services.test_schema_migration_version import _create_isolated_manager, _drop_isolated_schema
from yuxi.services import desktop_conversation_file_service as service, iam_service as iam
from yuxi.storage.minio.client import MinIOClient, StorageError
from yuxi.storage.postgres.models_business import (
    Base,
    Department,
    DesktopConversationEvent,
    DesktopConversationFile,
    User,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """隔离 Schema 不依赖部署中的 API。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建沙盒。"""
    yield


@pytest_asyncio.fixture
async def files(monkeypatch):
    """在独立 Schema 使用真实 repository，以有命名空间守卫的对象替身隔离 MinIO。"""
    schema, control, engine, _ = await _create_isolated_manager("pytest_desktop_file_tx")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda conn: Base.metadata.create_all(
                    conn,
                    tables=[
                        Department.__table__,
                        User.__table__,
                        DesktopConversationEvent.__table__,
                        DesktopConversationFile.__table__,
                    ],
                )
            )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            department = Department(name="file-test")
            db.add(department)
            await db.flush()
            user = User(
                uid="file-owner",
                username="file-owner",
                password_hash="fixture",
                role="admin",
                department_id=department.id,
            )
            db.add(user)
            await db.flush()
            user_id = user.id
            db.add(
                DesktopConversationEvent(
                    user_id=user_id,
                    device_id="device",
                    agent_id="expert",
                    agent_name="Expert",
                    event_id="event",
                    thread_id="thread",
                    event_type="user_message",
                    content="fixture",
                    timestamp=datetime(2026, 12, 1),
                )
            )
            await db.commit()
        for name, value in {
            "MINIO_BUCKET_PREFIX": "file-test",
            "MINIO_DOCUMENT_BUCKET": "file-test-private",
            "MINIO_IMAGE_BUCKET": "file-test-images",
            "MINIO_PUBLIC_BUCKET": "file-test-public",
        }.items():
            monkeypatch.setenv(name, value)
        guard = MinIOClient()
        objects = {}
        state = SimpleNamespace(
            sessions=sessions, user_id=user_id, objects=objects, uploads=0, before_upload=None, fail_upload=False
        )

        async def upload(bucket, name, content, _content_type):
            state.uploads += 1
            if state.before_upload is not None:
                await state.before_upload()
            guard._require_owned_bucket(bucket)
            if state.fail_upload:
                raise StorageError("injected unavailable storage")
            objects[bucket, name] = content

        async def download(bucket, name):
            guard._require_owned_bucket(bucket)
            assert engine.pool.checkedout() == 0, "download retained a database connection"
            return objects[bucket, name]

        monkeypatch.setattr(
            service, "get_minio_client", lambda: SimpleNamespace(aupload_file=upload, adownload_file=download)
        )
        yield state
    finally:
        await _drop_isolated_schema(schema, control, engine)


def metadata(**changes):
    """返回合法、稳定的交付来源。"""
    return {
        "device_id": "device",
        "agent_id": "expert",
        "thread_id": "thread",
        "source_id": "source",
        "timestamp": "2026-12-01T00:00:00Z",
        **changes,
    }


async def send_file(files, *, content=b"generated", fields=None):
    """复用真实鉴权后的会话，提交稳定来源和文件。"""
    values = fields or metadata()
    fields = SimpleNamespace(**{**values, "timestamp": datetime.fromisoformat(values["timestamp"])})
    async with files.sessions() as db:
        try:
            user = await db.get(User, files.user_id)
            upload = UploadFile(io.BytesIO(content), filename="report.txt")
            try:
                return await service.store_conversation_file(db, user, fields, upload)
            finally:
                await upload.close()
        except BaseException:
            await db.rollback()
            raise


async def test_roundtrip_retry_conflict_and_source_isolation(files):
    """配置私有桶可读写；重试只返回原确认，相同字节的不同来源各自保留。"""
    first = await send_file(files)
    receipt = first
    assert receipt["sha256"] == hashlib.sha256(b"generated").hexdigest()
    retries = await asyncio.gather(send_file(files), send_file(files))
    assert retries == [receipt, receipt]
    assert files.uploads == 1
    with pytest.raises(HTTPException) as conflict:
        await send_file(files, content=b"changed")
    assert conflict.value.status_code == 409
    assert files.uploads == 1
    other = await send_file(files, fields=metadata(source_id="other-source"))
    assert other["id"] != receipt["id"]
    async with files.sessions() as db:
        rows = list(await db.scalars(select(DesktopConversationFile)))
        assert len(rows) == 2
        assert all(row.object_name.startswith("desktop-conversation-files/") for row in rows)
        assert all(files.objects["file-test-private", row.object_name] == b"generated" for row in rows)
    async with files.sessions() as db:
        downloaded = await service.download_conversation_file(db, receipt["id"])
    assert downloaded.body == b"generated"
    assert downloaded.headers["cache-control"] == "private, no-store"


async def test_upload_releases_connection_before_file_read_and_storage(files):
    """鉴权查询之后读文件和等待对象存储都不保留数据库连接。"""
    async with files.sessions() as db:
        user = await db.get(User, files.user_id)

        class ObservedUpload(UploadFile):
            async def read(self, size=-1):
                assert not db.in_transaction(), "file read retained the authentication transaction"
                return await super().read(size)

        async def observe():
            assert not db.in_transaction(), "object upload retained a transaction"
            async with files.sessions() as observer:
                assert list(await observer.scalars(select(DesktopConversationFile))) == []

        files.before_upload = observe
        upload = ObservedUpload(io.BytesIO(b"generated"), filename="report.txt")
        fields = SimpleNamespace(**{**metadata(), "timestamp": datetime(2026, 12, 1, tzinfo=UTC)})
        try:
            receipt = await service.store_conversation_file(db, user, fields, upload)
        finally:
            await upload.close()
        assert not db.in_transaction()
        assert receipt["size"] == 9


async def test_concurrent_first_uploads_converge_after_external_io(files):
    """两个上传同时到达对象存储，再由唯一来源约束产生同一确认。"""
    barrier = asyncio.Barrier(2)

    async def overlap():
        await asyncio.wait_for(barrier.wait(), timeout=5)

    files.before_upload = overlap
    responses = await asyncio.gather(send_file(files), send_file(files))
    assert responses[0] == responses[1]
    async with files.sessions() as db:
        assert len(list(await db.scalars(select(DesktopConversationFile)))) == 1


async def test_conversation_removed_during_upload_is_not_confirmed(files):
    """外部等待期间会话删除后不能发布文件元数据。"""

    async def remove_conversation():
        async with files.sessions() as db:
            await db.execute(delete(DesktopConversationEvent))
            await db.commit()

    files.before_upload = remove_conversation
    with pytest.raises(HTTPException) as missing:
        await send_file(files)
    assert missing.value.status_code == 404
    assert len(files.objects) == 1
    async with files.sessions() as db:
        assert list(await db.scalars(select(DesktopConversationFile))) == []


async def test_concurrent_conflicting_content_preserves_confirmed_bytes(files):
    """同来源的并发冲突各写内容键，失败请求不能覆盖已确认对象。"""
    barrier = asyncio.Barrier(2)

    async def overlap():
        await asyncio.wait_for(barrier.wait(), timeout=5)

    files.before_upload = overlap
    results = await asyncio.gather(
        send_file(files, content=b"first"), send_file(files, content=b"second"), return_exceptions=True
    )
    confirmed = [item for item in results if isinstance(item, dict)]
    rejected = [item for item in results if isinstance(item, HTTPException)]
    assert len(confirmed) == len(rejected) == 1
    assert rejected[0].status_code == 409
    async with files.sessions() as db:
        row = (await db.scalars(select(DesktopConversationFile))).one()
        content = files.objects["file-test-private", row.object_name]
        assert hashlib.sha256(content).hexdigest() == row.sha256 == confirmed[0]["sha256"]


async def test_storage_failure_leaves_no_confirmation_and_retry_recovers(files):
    """对象未保存时返回服务不可用，不写已确认行，恢复后同来源可补传。"""
    files.fail_upload = True
    with pytest.raises(HTTPException) as failed:
        await send_file(files)
    assert failed.value.status_code == 503
    assert "injected" not in str(failed.value.detail)
    async with files.sessions() as db:
        assert list(await db.scalars(select(DesktopConversationFile))) == []
    files.fail_upload = False
    recovered = await send_file(files)
    assert recovered["size"] == 9


async def test_minio_transport_failure_returns_503_without_confirmation(files, monkeypatch):
    """真实 MinIO 适配器的连接故障归类为可退避失败，不发布文件记录。"""
    client = MinIOClient()

    def offline(**_kwargs):
        raise MaxRetryError(None, "http://storage.example")

    client._client = SimpleNamespace(bucket_exists=offline)
    monkeypatch.setattr(service, "get_minio_client", lambda: client)
    with pytest.raises(HTTPException) as failed:
        await send_file(files)
    assert failed.value.status_code == 503
    assert "storage.example" not in str(failed.value.detail)
    async with files.sessions() as db:
        assert list(await db.scalars(select(DesktopConversationFile))) == []


async def test_metadata_transaction_failure_retains_object_for_safe_retry(files, monkeypatch):
    """对象成功而元数据提交失败不发确认，不删除并发请求可能引用的对象。"""
    original = service.DesktopConversationFileRepository.create_locked

    async def fail_after_insert(repo, values):
        await original(repo, values)
        raise RuntimeError("injected metadata failure")

    with monkeypatch.context() as patch:
        patch.setattr(service.DesktopConversationFileRepository, "create_locked", fail_after_insert)
        with pytest.raises(RuntimeError, match="injected metadata failure"):
            await send_file(files)
    assert len(files.objects) == 1
    async with files.sessions() as db:
        assert list(await db.scalars(select(DesktopConversationFile))) == []
    recovered = await send_file(files)
    assert recovered["size"] == 9
    assert len(files.objects) == 1


async def test_iam_external_call_releases_connection_and_rechecks_disabled_user(files, monkeypatch):
    """外部鉴权期间不持事务；并发停用账号后必须从数据库重读并拒绝。"""
    identity = iam.IAMIdentity(
        user_id="22222222-2222-4222-8222-222222222222",
        tenant_id="11111111-1111-4111-8111-111111111111",
        emp_id="fixture",
        emp_name="Fixture",
        user_status=1,
        plat_admin=0,
        plat_tenant_admin=0,
    )
    config = iam.IAMConfig(enabled=True, tenant_id=str(identity.tenant_id))
    async with files.sessions() as db:
        user = await db.get(User, files.user_id)
        user.uid = "iam_" + identity.user_id.hex
        await db.commit()
        await db.refresh(user)
        assert db.in_transaction()

        async def session_id(_secret):
            assert not db.in_transaction(), "IAM credential lookup retained a database transaction"
            return "fixture-session"

        async def introspect(_session, _config):
            assert not db.in_transaction(), "IAM introspection retained a database transaction"
            async with files.sessions() as other:
                disabled = await other.get(User, files.user_id)
                disabled.is_deleted = 1
                await other.commit()
            return identity

        monkeypatch.setattr(iam, "get_iam_device_session", session_id)
        monkeypatch.setattr(iam, "get_iam_identity", introspect)
        with pytest.raises(HTTPException) as denied:
            await iam.validate_iam_api_user(user, db, config, "fixture-device-key")
        assert denied.value.status_code == 403
        assert denied.value.detail["code"] == "iam_local_account_disabled"
