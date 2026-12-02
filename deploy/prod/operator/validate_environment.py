"""在修改生产数据前拒绝未填写的运维配置；仅使用 Python 标准库。"""

import os
from urllib.parse import urlsplit
from uuid import UUID


def validate(values):
    """检查必填值和 IAM 路径，错误只报告变量名，不输出凭据。"""
    required = [
        "POSTGRES_URL",
        "REDIS_URL",
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
        "MINIO_URI",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "MILVUS_URI",
        "IAM_BASE_URL",
        "IAM_PUBLIC_WEB_URL",
        "IAM_APP_URL",
        "IAM_CALLBACK_URL",
        "IAM_ISSUER_URL",
        "IAM_CLIENT_ID",
        "IAM_CLIENT_SECRET",
        "IAM_SERVICE_KEY",
        "IAM_TENANT_ID",
        "IAM_TENANT_CODE",
        "IAM_SUBSYSTEM_CODE",
        "JWT_SECRET_KEY",
        "API_KEY_DERIVATION_SECRET",
        "SANDBOX_PROVISIONER_TOKEN",
    ]
    missing = [key for key in required if not values.get(key, "").strip() or "CHANGE_ME" in values[key]]
    if missing:
        raise ValueError("请先填写 secrets/runtime.env：" + ", ".join(missing))
    if values.get("IAM_ENABLED", "").lower() != "true":
        raise ValueError("生产环境必须启用 IAM_ENABLED=true")
    UUID(values["IAM_TENANT_ID"])
    gateway = values["IAM_PUBLIC_WEB_URL"]
    address = urlsplit(gateway)
    if address.scheme != "https" or not address.hostname or address.path or address.query or address.fragment:
        raise ValueError("IAM_PUBLIC_WEB_URL 必须是无尾斜杠的生产 HTTPS 网关根地址")
    for key, suffix in [
        ("IAM_BASE_URL", "/iam/v1"),
        ("IAM_APP_URL", "/work"),
        ("IAM_CALLBACK_URL", "/work/sso/callback"),
        ("IAM_ISSUER_URL", ""),
    ]:
        if values[key] != gateway + suffix:
            raise ValueError(key + " 与 IAM_PUBLIC_WEB_URL 不一致")
    keys = [values[k] for k in ["JWT_SECRET_KEY", "API_KEY_DERIVATION_SECRET", "SANDBOX_PROVISIONER_TOKEN"]]
    if min(map(len, keys)) < 32 or len(set(keys)) != 3:
        raise ValueError("三项系统密钥须各不少于32字符且互不相同")
    for key, schemes in [
        ("POSTGRES_URL", {"postgresql", "postgresql+asyncpg", "postgresql+psycopg"}),
        ("REDIS_URL", {"redis", "rediss"}),
        ("MINIO_URI", {"http"}),
        ("MILVUS_URI", {"http", "https"}),
        ("NEO4J_URI", {"bolt", "bolt+s", "neo4j", "neo4j+s"}),
    ]:
        parsed = urlsplit(values[key])
        if parsed.scheme not in schemes or not parsed.hostname or parsed.hostname in {"localhost", "127.0.0.1"}:
            raise ValueError(key + " 不是有效的外置服务地址")


if __name__ == "__main__":
    validate(os.environ)
    print("运维必填配置检查通过")
