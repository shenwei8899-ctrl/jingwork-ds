"""MinIO 上传将底层连接故障归类为可识别的存储失败。"""

from unittest.mock import Mock

import pytest
from minio import Minio
from urllib3.exceptions import MaxRetryError

from yuxi.storage.minio.client import MinIOClient, StorageError


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "operation,failed_method",
    [
        ("ensure_bucket_exists", "bucket_exists"),
        ("upload_file", "bucket_exists"),
        ("upload_file", "put_object"),
    ],
)
def test_upload_transport_failure_preserves_cause(operation, failed_method):
    client = MinIOClient()
    sdk = Mock(spec=Minio)
    sdk.bucket_exists.return_value = True
    client._client = sdk
    failure = MaxRetryError(None, "/private-bucket", reason=ConnectionError("connection refused"))
    getattr(sdk, failed_method).side_effect = failure
    bucket = client.get_kb_bucket("documents")

    with pytest.raises(StorageError) as error:
        if operation == "ensure_bucket_exists":
            client.ensure_bucket_exists(bucket)
        else:
            client.upload_file(bucket, "conversation-files/source/digest", b"content")

    assert error.value.__cause__ is failure
    if failed_method == "bucket_exists":
        sdk.put_object.assert_not_called()


@pytest.mark.parametrize("failed_method", ["bucket_exists", "put_object"])
def test_upload_does_not_reclassify_programming_errors(failed_method):
    client = MinIOClient()
    sdk = Mock(spec=Minio)
    sdk.bucket_exists.return_value = True
    client._client = sdk
    failure = TypeError("adapter programming error")
    getattr(sdk, failed_method).side_effect = failure

    with pytest.raises(TypeError) as error:
        client.upload_file(client.get_kb_bucket("documents"), "conversation-files/source/digest", b"content")

    assert error.value is failure
