#!/usr/bin/env python3
"""从源码构建生产镜像，生成支持运维填写配置的完整交付目录。"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import secrets
import subprocess
import tempfile
import tomllib
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "admin/jingwork"
REGISTRY = "docker.hnjing.com:5000"
REPOSITORIES = {name: f"{REGISTRY}/aim/jingwork-{name}" for name in ["api", "web", "provisioner", "sandbox"]}
ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    ]
)


def main(argv=None):
    """开发侧构建镜像，交付支持预填配置和运维填写配置两种模式。"""
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    build = actions.add_parser("build", help="从当前完整源码构建并推送四个生产镜像")
    build.add_argument("--manifest", type=Path, default=APP / ".tmp/production-build.json")
    build.add_argument(
        "--state-dir",
        type=Path,
        default=Path.home() / ".local/state/jingwork-production",
    )
    build.add_argument(
        "--sandbox-source",
        default="enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox:1.11.0",
    )
    configure = actions.add_parser("configure", help="从测试运行配置生成可编辑的私有生产配置，不复制业务数据")
    configure.add_argument("--source-env", type=Path, required=True)
    configure.add_argument("--downloads-dir", type=Path, required=True)
    configure.add_argument("--output", type=Path, default=ROOT / "deploy/prod/production.private.json")
    package = actions.add_parser("package", help="用已发布镜像和权威生产配置生成交付包")
    package.add_argument("--manifest", type=Path, default=APP / ".tmp/production-build.json")
    package.add_argument("--config", type=Path, required=True)
    package.add_argument("--output", type=Path, default=ROOT / "deploy/prod/release")
    package.add_argument("--operator-config", action="store_true", help="生成运维填写占位符的完整交付包")
    args = parser.parse_args(argv)
    os.umask(0o077)
    if args.action == "build":
        build_release(args)
    elif args.action == "configure":
        configure_release(args)
    else:
        package_release(args)


def configure_release(args):
    """运行密钥重新生成且禁止覆盖既有配置，未知生产凭据保持必填。"""
    if args.output.exists() or args.output.with_suffix(".env").exists():
        raise ValueError("私有配置已存在，请编辑并复用；禁止无意轮换生产密钥")
    source = read_environment(args.source_env)
    gateway = source["IAM_PUBLIC_WEB_URL"].rstrip("/")
    values = {
        key: value
        for key, value in source.items()
        if key.startswith("IAM_") or key in ["NO_PROXY", "no_proxy", "SANDBOX_RUNTIME_PROFILE"]
    }
    for key in [
        "JWT_SECRET_KEY",
        "API_KEY_DERIVATION_SECRET",
        "SANDBOX_PROVISIONER_TOKEN",
    ]:
        values[key] = secrets.token_urlsafe(48)
    values.update(
        {
            "YUXI_INSTANCE_ID": "jingwork-prod",
            "MINIO_BUCKET_PREFIX": "work-prod",
            "MILVUS_DB": "work_prod",
            "MILVUS_COLLECTION_PREFIX": "work_prod",
            "NEO4J_LABEL_PREFIX": "work_prod",
        }
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    env_path = args.output.with_suffix(".env")
    env_path.write_text("".join(k + "=" + v + "\n" for k, v in sorted(values.items())))
    env_path.chmod(0o600)
    config = {
        "server": {
            "host_data_bind_root": "/datas/root-bind",
            "host_data_root": "/datas/docker",
            "host_gateway_url": gateway,
            "host_docker_network": "aim_net",
            "host_gateway_service_name": "aim_gtw_gateway",
            "host_gateway_service_config": "/aim_gtw_gateway/conf.d/aim.conf",
        },
        "environment_file": env_path.name,
        "downloads_dir": str(args.downloads_dir.resolve()),
        "source_layout": "current-v073",
        "source_milvus_db": "default",
        "storage_migration": "fresh",
        "connections": {
            "postgres": {
                "host": "",
                "port": 5432,
                "user": "work_prod",
                "database": "work_prod",
                "password": "",
            },
            "redis": {"url": ""},
            "neo4j": {
                "uri": "bolt://192.168.50.103:17687",
                "username": "work_prod",
                "password": "",
            },
            "milvus": {
                "uri": "http://192.168.50.95:19530",
                "database": "work_prod",
                "token": "",
            },
            "minio": {
                "uri": "http://192.168.50.103:19000",
                "access_key": "",
                "secret_key": "",
                "bucket_prefix": "work-prod",
                "documents_bucket": "work-prod",
                "images_bucket": "work-prod",
                "public_bucket": "work-prod-public",
            },
        },
    }
    write_json(args.output, config)
    print("已生成私有配置：" + str(args.output.resolve()))
    print("可在打包侧填写生产凭据，或通过 package --operator-config 交给运维填写占位符。")


def apply_connections(config, environment):
    """独立字段组装数据库 URL 并正确编码凭据，运维无需手工转义密码。"""
    from urllib.parse import quote

    if "connections" not in config:
        return environment
    values = dict(environment)
    connection = config["connections"]
    required = {
        "postgres": ["host", "user", "database", "password"],
        "redis": ["url"],
        "neo4j": ["uri", "username", "password"],
        "milvus": ["uri", "database"],
        "minio": [
            "uri",
            "access_key",
            "secret_key",
            "bucket_prefix",
            "documents_bucket",
            "images_bucket",
            "public_bucket",
        ],
    }
    for store, keys in required.items():
        for key in keys:
            if not isinstance(connection.get(store, {}).get(key), str) or not connection[store][key].strip():
                raise ValueError("生产必填配置未完成：connections." + store + "." + key)
    pg = connection["postgres"]
    if not isinstance(pg.get("port"), int) or not 0 < pg["port"] < 65536:
        raise ValueError("PostgreSQL port 不合法")
    values["POSTGRES_URL"] = (
        f"postgresql+asyncpg://{quote(pg['user'], safe='')}:{quote(pg['password'], safe='')}"
        f"@{pg['host']}:{pg['port']}/{quote(pg['database'], safe='')}"
    )
    values["REDIS_URL"] = connection["redis"]["url"]
    values.update(
        {
            "NEO4J_URI": connection["neo4j"]["uri"],
            "NEO4J_USERNAME": connection["neo4j"]["username"],
            "NEO4J_PASSWORD": connection["neo4j"]["password"],
            "MILVUS_URI": connection["milvus"]["uri"],
            "MILVUS_DB": connection["milvus"]["database"],
            "MILVUS_TOKEN": connection["milvus"].get("token", ""),
        }
    )
    for key, field in [
        ("MINIO_URI", "uri"),
        ("MINIO_ACCESS_KEY", "access_key"),
        ("MINIO_SECRET_KEY", "secret_key"),
        ("MINIO_BUCKET_PREFIX", "bucket_prefix"),
        ("MINIO_DOCUMENT_BUCKET", "documents_bucket"),
        ("MINIO_IMAGE_BUCKET", "images_bucket"),
        ("MINIO_PUBLIC_BUCKET", "public_bucket"),
    ]:
        values[key] = connection["minio"][field]
    config["minio_proxy_url"] = values["MINIO_URI"]
    return values


def operator_environment(config, source):
    """保留已知生产存储位置，移除测试 IAM 配置，未知连接由运维填写。"""
    import copy

    config = copy.deepcopy(config)
    connection = config["connections"]
    for store, key in [
        ("postgres", "host"),
        ("postgres", "password"),
        ("neo4j", "password"),
        ("minio", "access_key"),
        ("minio", "secret_key"),
    ]:
        if not connection[store][key]:
            connection[store][key] = "CHANGE_ME_" + store.upper() + "_" + key.upper()
    if not connection["redis"]["url"]:
        connection["redis"]["url"] = "redis://:CHANGE_ME_REDIS_PASSWORD@CHANGE_ME_REDIS_HOST:6379/0"
    values = {k: v for k, v in source.items() if not k.startswith("IAM_") and k not in {"NO_PROXY", "no_proxy"}}
    gateway = "https://CHANGE_ME_GATEWAY_HOST"
    config["server"]["host_gateway_url"] = gateway
    values["IAM_ENABLED"] = "true"
    for key in [
        "IAM_CLIENT_ID",
        "IAM_CLIENT_SECRET",
        "IAM_SERVICE_KEY",
        "IAM_TENANT_ID",
        "IAM_TENANT_CODE",
        "IAM_SUBSYSTEM_CODE",
    ]:
        values[key] = "CHANGE_ME_" + key
    for key, suffix in [
        ("IAM_BASE_URL", "/iam/v1"),
        ("IAM_PUBLIC_WEB_URL", ""),
        ("IAM_APP_URL", "/work"),
        ("IAM_CALLBACK_URL", "/work/sso/callback"),
        ("IAM_ISSUER_URL", ""),
    ]:
        values[key] = gateway + suffix
    return config, apply_connections(config, values)


def build_release(args):
    """在唯一发布机持锁构建，失败也消费日序号，已发布 tag 永不覆盖。"""
    versions = [
        tomllib.loads((APP / path).read_text())["project"]["version"]
        for path in ["backend/pyproject.toml", "backend/package/pyproject.toml"]
    ]
    versions.append(json.loads((APP / "web/package.json").read_text())["version"])
    if len(set(versions)) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", versions[0]):
        raise ValueError("API、包、Web 必须使用一致的三段 version")
    subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, check=True)
    if not shutil.which("skopeo"):
        raise ValueError("发布构建机需要 skopeo，以显式 HTTP 协议向平台私仓推送镜像")
    architecture = subprocess.check_output(["docker", "info", "--format", "{{.Architecture}}"], text=True).strip()
    if architecture not in ["x86_64", "amd64"]:
        raise ValueError("生产发布构建机必须为 Linux amd64；禁止误发布本机 Apple 芯片镜像")
    args.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    (APP / ".tmp").mkdir(exist_ok=True)
    registry = Registry()
    with build_lock(args.state_dir):
        tag = reserve_tag(args.state_dir, versions[0], registry)
        with tempfile.TemporaryDirectory(prefix="prod-build-", dir=APP / ".tmp") as temporary:
            context = Path(temporary)
            source = snapshot_source(context)
            dockerfile = (context / "docker/api.Dockerfile").read_text()
            (context / "docker/api.Dockerfile").write_text(
                dockerfile + "\nUSER root\nCOPY production-runtime/ /opt/jingwork/\nUSER 1000:1000\n"
            )
            build_env = {
                k: v for k, v in os.environ.items() if k.lower() not in ["http_proxy", "https_proxy", "all_proxy"]
            }
            images = {}
            specifications = [
                ("api", "docker/api.Dockerfile", []),
                (
                    "web",
                    "docker/web.Dockerfile",
                    [
                        "--target",
                        "production",
                        "--build-arg",
                        "VITE_APP_BASE_PATH=/work/",
                    ],
                ),
                ("provisioner", "docker/sandbox_provisioner/Dockerfile", []),
                (
                    "sandbox",
                    "docker/sandbox-runtime/Dockerfile",
                    ["--build-arg", "SANDBOX_SOURCE=" + args.sandbox_source],
                ),
            ]
            for role, dockerfile_path, extra in specifications:
                build_context = (
                    context / ("docker/sandbox_provisioner" if role == "provisioner" else "docker/sandbox-runtime")
                    if role in ["provisioner", "sandbox"]
                    else context
                )
                dockerfile_path = "Dockerfile" if role in ["provisioner", "sandbox"] else dockerfile_path
                image = REPOSITORIES[role] + ":" + tag
                command = [
                    "docker",
                    "build",
                    "--platform",
                    "linux/amd64",
                    "--build-arg",
                    "HTTP_PROXY=",
                    "--build-arg",
                    "HTTPS_PROXY=",
                    "--build-arg",
                    "ALL_PROXY=",
                    "--label",
                    "org.opencontainers.image.version=" + tag,
                    "--label",
                    "com.hnjing.jingwork.source-sha256=" + source["sha256"],
                    "-t",
                    image,
                    "-f",
                    str(build_context / dockerfile_path),
                    *extra,
                    str(build_context),
                ]
                run_logged(command, APP / ".tmp" / f"{tag}-{role}.log", env=build_env)
                if role == "api":
                    smoke = (
                        "import os;assert os.getuid()==1000;import server.main;"
                        "from yuxi.storage.namespace_migration import create_migration;"
                        "assert os.access('/opt/jingwork/initialize.py',os.R_OK)"
                    )
                    run_logged(
                        [
                            "docker",
                            "run",
                            "--rm",
                            "--network",
                            "none",
                            "--entrypoint",
                            "python",
                            image,
                            "-c",
                            smoke,
                        ],
                        APP / ".tmp" / f"{tag}-api-import.log",
                    )
                images[role] = publish_image(role, tag, registry)
            manifest = {
                "version": versions[0],
                "tag": tag,
                "platform": "linux/amd64",
                "created_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                "registry": REGISTRY,
                "source": source,
                "images": images,
                "sandbox_upstream": args.sandbox_source,
            }
            write_json(args.manifest, manifest)
            print("生产镜像已发布：" + tag)
            print("构建清单：" + str(args.manifest.resolve()))


def package_release(args):
    """配置、镜像及桌面文件全部校验后原子发布交付目录，失败保留原交付包。"""
    manifest = json.loads(args.manifest.read_text())
    registry = Registry()
    validate_manifest(manifest, registry)
    validate_sources(manifest)
    config_path = args.config.resolve()
    config = json.loads(config_path.read_text())
    env_path = Path(config["environment_file"])
    if not env_path.is_absolute():
        env_path = config_path.parent / env_path
    operator = getattr(args, "operator_config", False)
    source_values = read_environment(env_path)
    if operator:
        config, environment = operator_environment(config, source_values)
    else:
        environment = apply_connections(config, source_values)
    validate_production_config(config, environment, allow_operator_placeholders=operator)
    downloads = Path(config["downloads_dir"])
    if not downloads.is_absolute():
        downloads = config_path.parent / downloads
    artifacts = desktop_artifacts()
    for artifact in artifacts:
        path = downloads / artifact["version"] / artifact["filename"]
        if path.stat().st_size != artifact["bytes"] or file_hash(path) != artifact["sha256"]:
            raise ValueError("桌面安装包大小或摘要不匹配：" + artifact["filename"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    (APP / ".tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="prod-package-", dir=APP / ".tmp") as temporary:
        stage = Path(temporary) / "release"
        stage.mkdir(mode=0o700)
        app = stage / "jingwork"
        for name in [
            "secrets",
            "config",
            "state/threads",
            "state/skill-sources",
            "state/skill-projections",
            "state/deployment",
            "downloads/releases",
        ]:
            (app / name).mkdir(parents=True, exist_ok=True, mode=0o700)
        environment = runtime_environment(config, environment)
        (app / "secrets/runtime.env").write_text("".join(k + "=" + v + "\n" for k, v in sorted(environment.items())))
        (app / "secrets/runtime.env").chmod(0o600)
        provisioner_keys = [
            "SANDBOX_PROVISIONER_TOKEN",
            "SANDBOX_EXEC_TIMEOUT_SECONDS",
            "SANDBOX_MEM_LIMIT",
            "SANDBOX_CPUS",
            "SANDBOX_PIDS_LIMIT",
            "SANDBOX_IDLE_TIMEOUT_SECONDS",
            "SANDBOX_HEALTH_TIMEOUT_SECONDS",
            "SANDBOX_DELETE_CONCURRENCY",
            "SANDBOX_CONTAINER_STOP_TIMEOUT_SECONDS",
        ]
        (app / "secrets/provisioner.env").write_text(
            "".join(k + "=" + environment[k] + "\n" for k in provisioner_keys if k in environment)
        )
        (app / "secrets/provisioner.env").chmod(0o600)
        (app / "config/sandbox.env").write_text("# 沙盒不继承宿主机或后台密钥。\n")
        (app / "config/web.conf.template").write_text(
            (APP / "docker/nginx/default.conf")
            .read_text()
            .replace("http://api:5050/", "http://jingwork-api:5050/")
            .replace("http://minio:9000/", config["minio_proxy_url"].rstrip("/") + "/")
            .replace(
                "Host minio:9000",
                "Host " + config["minio_proxy_url"].split("://", 1)[1].rstrip("/"),
            )
        )
        compose = compose_spec(config, manifest)
        if operator:
            shutil.copyfile(
                ROOT / "deploy/prod/operator/validate_environment.py", app / "config/validate-environment.py"
            )
            compose["services"]["initialize"]["volumes"].append(
                config["server"]["host_data_bind_root"].rstrip("/")
                + "/jingwork/config/validate-environment.py:/app/validate-environment.py:ro"
            )
            compose["services"]["initialize"]["command"] = [
                "sh",
                "-c",
                "python /app/validate-environment.py && python /opt/jingwork/initialize.py",
            ]
        write_json(app / "compose.yaml", compose)
        gateway = app / "platform"
        gateway.mkdir(parents=True)
        (gateway / "aim-work.locations.inc").write_bytes((APP / "deploy/nginx/aim-work.locations.inc").read_bytes())
        for artifact in artifacts:
            source = downloads / artifact["version"] / artifact["filename"]
            destination = app / "downloads/releases" / artifact["version"] / artifact["filename"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            destination.chmod(0o444)
        for directory in (app / "downloads").rglob("*"):
            if directory.is_dir():
                directory.chmod(0o755)
        (app / "downloads").chmod(0o755)
        (app / "downloads/releases").chmod(0o755)
        checksums = "".join(a["sha256"] + "  " + a["filename"] + "\n" for a in artifacts)
        checksum_file = app / "downloads/releases" / artifacts[0]["version"] / "SHA256SUMS-all-platforms"
        checksum_file.write_text(checksums)
        checksum_file.chmod(0o444)
        doc = render_instructions(config, manifest, operator=operator)
        (stage / "生产部署操作说明.txt").write_text(doc)
        public = {
            **manifest,
            "deployment": {
                "root_bind": config["server"]["host_data_bind_root"],
                "gateway_url": config["server"]["host_gateway_url"],
                "network": config["server"]["host_docker_network"],
                "storage_migration": config["storage_migration"],
            },
            "desktop_artifacts": artifacts,
            "delivery_complete": True,
            "configuration_status": "operator_fill_required" if operator else "configured",
            "configuration_files": ["jingwork/secrets/runtime.env"],
            "operator_placeholders": sorted(
                {token for value in environment.values() for token in re.findall(r"CHANGE_ME_[A-Z0-9_]+", value)}
            ),
        }
        if operator and (args.output / "verification").is_dir():
            shutil.copytree(args.output / "verification", stage / "verification/previous-isolated-rehearsal")
        if operator:
            (stage / "验证记录.txt").write_text(
                "本包为运维填写配置的完整交付包，镜像版本：" + manifest["tag"] + "。\n"
                "同版本镜像的完整隔离业务演练见 verification/previous-isolated-rehearsal（如有）。\n"
                "占位符未填写时 initialize 在任何迁移前失败；真实生产连接及填写后的业务验收由上线现场完成。\n"
            )
        write_json(stage / "release-manifest.json", public)
        (stage / "SHA256SUMS").write_text(
            "".join(
                file_hash(p) + "  " + str(p.relative_to(stage)) + "\n" for p in sorted(stage.rglob("*")) if p.is_file()
            )
        )
        # Compose 在构建机上校验交付文件，不能依赖源码树、额外 env 或本机端口。
        subprocess.run(
            ["docker", "compose", "-f", str(app / "compose.yaml"), "config", "--quiet"],
            check=True,
        )
        if stage.stat().st_dev != args.output.parent.stat().st_dev:
            raise ValueError("交付输出与项目 .tmp 必须位于同一文件系统，以便原子发布")
        previous = None
        if args.output.exists():
            if not (args.output / "release-manifest.json").is_file():
                raise ValueError("输出目录已存在但不是本脚本生成的 release，拒绝覆盖")
            previous = Path(temporary) / "previous-release"
            os.replace(args.output, previous)
        try:
            os.replace(stage, args.output)
        except BaseException:
            if args.output.exists():
                shutil.rmtree(args.output)
            if previous:
                os.replace(previous, args.output)
            raise
    print("生产交付目录：" + str(args.output.resolve()))
    print("包含私有配置，请通过受保护通道交付，禁止提交 Git。")


def runtime_environment(config, values):
    """把运行参数写入 raw env，保留凭据中的字面字符。"""
    values = dict(values)
    root = config["server"]["host_data_bind_root"].rstrip("/") + "/jingwork"
    values.update(
        {
            "RUNNING_IN_DOCKER": "true",
            "YUXI_ENV": "production",
            "PYTHONPATH": "/app/package",
            "YUXI_RUNTIME_DIR": "/app/runtime/production",
            "YUXI_USER_DATA_DIR": "/app/user-data",
            "YUXI_SKILL_DATA_DIR": "/app/skill-sources",
            "YUXI_SKILL_PROJECTION_DIR": "/app/skill-projections",
            "YUXI_LEGACY_STORAGE_DIR": "/app/legacy-saves",
            "SANDBOX_PROVIDER": "provisioner",
            "SANDBOX_PROVISIONER_URL": "http://sandbox-provisioner:8002",
            "DOCKER_USER_DATA_HOST_PATH": root + "/state/threads",
            "DOCKER_SKILL_PROJECTIONS_HOST_PATH": root + "/state/skill-projections",
            "DOCKER_SANDBOX_PREFIX": "jingwork-prod-sandbox",
            "DOCKER_NETWORK_PREFIX": "jingwork-prod-sandbox",
            "SANDBOX_ENV_FILE": "/app/sandbox.env",
            "SANDBOX_RUNTIME_PROFILE": values.get(
                "SANDBOX_RUNTIME_PROFILE",
                config.get("_sandbox_runtime_profile", "core"),
            ),
            "MINIO_PUBLIC_URL": "/work/minio",
            "JINGWORK_STORAGE_MIGRATION": config["storage_migration"],
            "JINGWORK_SOURCE_MILVUS_DB": config["source_milvus_db"],
        }
    )
    return values


def compose_spec(config, manifest):
    """使用绝对 bind 路径和固定镜像，平台网络已由平台运维提供。"""
    root = config["server"]["host_data_bind_root"].rstrip("/") + "/jingwork"
    images = {role: item["reference"] for role, item in manifest["images"].items()}
    volumes = [
        root + "/state/threads:/app/user-data",
        root + "/state/skill-sources:/app/skill-sources",
        root + "/state/skill-projections:/app/skill-projections",
    ]
    env_file = [{"path": "./secrets/runtime.env", "format": "raw"}]
    logging = {"driver": "json-file", "options": {"max-size": "50m", "max-file": "3"}}
    shared = {
        "image": images["api"],
        "working_dir": "/app",
        "user": "1000:1000",
        "env_file": env_file,
        "networks": ["private", "platform"],
        "volumes": volumes,
        "extra_hosts": ["host.docker.internal:host-gateway"],
        "logging": logging,
    }
    services = {}
    services["initialize"] = {
        **shared,
        "user": "0:0",
        "command": ["python", "/opt/jingwork/initialize.py"],
        "restart": "no",
        "volumes": volumes
        + [
            root + "/state:/app/legacy-saves",
            root + "/state/deployment:/app/deployment-state",
        ],
    }
    ready = {"initialize": {"condition": "service_completed_successfully"}}
    api = {
        **shared,
        "command": [
            "uv",
            "run",
            "--no-sync",
            "--no-dev",
            "uvicorn",
            "server.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "5050",
        ],
        "restart": "unless-stopped",
        "depends_on": {
            **ready,
            "sandbox-provisioner": {"condition": "service_healthy"},
        },
        "healthcheck": {
            "test": ["CMD", "curl", "-fsS", "http://127.0.0.1:5050/api/system/ready"],
            "interval": "10s",
            "timeout": "10s",
            "retries": 12,
            "start_period": "180s",
        },
        "networks": {"private": {}, "platform": {"aliases": ["jingwork-api"]}},
    }
    services["jingwork-api"] = api
    services["worker"] = {
        **shared,
        "command": [
            "uv",
            "run",
            "--no-sync",
            "--no-dev",
            "python",
            "-m",
            "server.worker_main",
        ],
        "restart": "unless-stopped",
        "depends_on": {
            **ready,
            "sandbox-provisioner": {"condition": "service_healthy"},
        },
        "healthcheck": {
            "test": ["CMD", "python", "-m", "yuxi.services.worker_health"],
            "interval": "10s",
            "timeout": "10s",
            "retries": 12,
            "start_period": "180s",
        },
    }
    # 管理服务只得到沙盒相关配置，不向它或沙盒传入 IAM、模型、数据库密钥。
    sandbox_env = {
        key: value
        for key, value in runtime_environment(config, {}).items()
        if key.startswith(("DOCKER_", "SANDBOX_")) and key not in ["SANDBOX_PROVISIONER_URL", "SANDBOX_PROVIDER"]
    }
    sandbox_env.update(
        {
            "PROVISIONER_BACKEND": "docker",
            "PROVISIONER_PUBLIC_URL": "http://sandbox-provisioner:8002",
            "SANDBOX_IMAGE": images["sandbox"],
        }
    )
    services["sandbox-provisioner"] = {
        "image": images["provisioner"],
        "pre_stop": [{"command": ["python", "/app/quiesce.py"]}],
        "stop_grace_period": "240s",
        "env_file": [{"path": "./secrets/provisioner.env", "format": "raw"}],
        "environment": sandbox_env,
        "volumes": volumes
        + [
            root + "/config/sandbox.env:/app/sandbox.env:ro",
            "/var/run/docker.sock:/var/run/docker.sock",
        ],
        "networks": {"private": {"gw_priority": 1}, "platform": {}},
        "extra_hosts": ["host.docker.internal:host-gateway"],
        "depends_on": ready,
        "restart": "unless-stopped",
        "healthcheck": {
            "test": [
                "CMD",
                "python",
                "-c",
                "import urllib.request;urllib.request.urlopen('http://localhost:8002/health').read()",
            ],
            "interval": "10s",
            "timeout": "5s",
            "retries": 12,
        },
        "logging": logging,
    }
    services["jingwork-web"] = {
        "image": images["web"],
        "environment": {
            "MINIO_BUCKET_PREFIX": config["_minio_prefix"],
            "MINIO_PUBLIC_BUCKET": config["_public_bucket"],
        },
        "volumes": [
            root + "/config/web.conf.template:/etc/nginx/templates/default.conf.template:ro",
            root + "/downloads/releases:/usr/share/nginx/html/downloads/releases:ro",
        ],
        "networks": {"private": {}, "platform": {"aliases": ["jingwork-web"]}},
        "depends_on": {"jingwork-api": {"condition": "service_healthy"}},
        "restart": "unless-stopped",
        "healthcheck": {
            "test": ["CMD", "wget", "-q", "--spider", "http://127.0.0.1/"],
            "interval": "10s",
            "timeout": "5s",
            "retries": 6,
        },
        "logging": logging,
    }
    return {
        "name": "jingwork-prod",
        "services": services,
        "networks": {
            "private": {"driver": "bridge"},
            "platform": {
                "external": True,
                "name": config["server"]["host_docker_network"],
            },
        },
    }


def validate_production_config(config, environment, *, allow_operator_placeholders=False):
    """权威生产值缺失或混入测试环境时，在生成交付目录前失败。"""
    from urllib.parse import urlsplit
    from uuid import UUID

    server = config["server"]
    if any(not isinstance(value, str) or "\n" in value or "\r" in value for value in environment.values()):
        raise ValueError("运行配置必须为单行字符串，禁止向 env 文件注入额外变量")
    for key in [
        "host_data_bind_root",
        "host_data_root",
        "host_gateway_url",
        "host_docker_network",
        "host_gateway_service_name",
        "host_gateway_service_config",
    ]:
        if not isinstance(server.get(key), str) or not server[key].strip():
            raise ValueError("缺少生产 server." + key)
    root = server["host_data_bind_root"]
    if not root.startswith("/") or any(c in root for c in ["..", "$", ":", "\n", " "]) or root in ["/", "/root"]:
        raise ValueError("host_data_bind_root 必须为明确的 root-bind 绝对目录")
    gateway = server["host_gateway_url"]
    parsed = urlsplit(gateway)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise ValueError("生产 host_gateway_url 必须为无尾斜杠的 HTTPS 网关根地址")
    for key in [
        "POSTGRES_URL",
        "REDIS_URL",
        "MINIO_URI",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "MILVUS_URI",
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
        "JWT_SECRET_KEY",
        "API_KEY_DERIVATION_SECRET",
        "SANDBOX_PROVISIONER_TOKEN",
        "YUXI_INSTANCE_ID",
        "MINIO_BUCKET_PREFIX",
        "MILVUS_DB",
        "MILVUS_COLLECTION_PREFIX",
        "NEO4J_LABEL_PREFIX",
        "IAM_ENABLED",
        "IAM_CLIENT_ID",
        "IAM_CLIENT_SECRET",
        "IAM_SERVICE_KEY",
        "IAM_TENANT_ID",
        "IAM_TENANT_CODE",
        "IAM_SUBSYSTEM_CODE",
    ]:
        value = environment.get(key, "")
        if (
            not value
            or value != value.strip()
            or re.search(
                r"<[^>]+>|CHANGE_ME|replace.me|example\.(com|test)",
                re.sub(r"CHANGE_ME_[A-Z0-9_]+", "", value) if allow_operator_placeholders else value,
                re.I,
            )
        ):
            raise ValueError("生产配置缺失或仍为示例/测试值：" + key)
    if environment["IAM_ENABLED"].lower() != "true":
        raise ValueError("生产必须启用 IAM，子系统编码取 IAM 已登记值，不以路径前缀替代编码")
    if not (allow_operator_placeholders and environment["IAM_TENANT_ID"] == "CHANGE_ME_IAM_TENANT_ID"):
        UUID(environment["IAM_TENANT_ID"])
    names = ["JWT_SECRET_KEY", "API_KEY_DERIVATION_SECRET", "SANDBOX_PROVISIONER_TOKEN"]
    if any(len(environment[k]) < 32 for k in names) or len({environment[k] for k in names}) != 3:
        raise ValueError("三项运行密钥须各不少于 32 字符且互不相同")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?", environment["MINIO_BUCKET_PREFIX"]):
        raise ValueError("MINIO_BUCKET_PREFIX 不合法")
    for key in ["MILVUS_DB", "MILVUS_COLLECTION_PREFIX", "NEO4J_LABEL_PREFIX"]:
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", environment[key]) or environment[key] == "default":
            raise ValueError("生产命名配置非法：" + key)
    if any(
        "test" in environment[key] or "rehearsal" in environment[key]
        for key in [
            "MINIO_BUCKET_PREFIX",
            "MILVUS_DB",
            "MILVUS_COLLECTION_PREFIX",
            "NEO4J_LABEL_PREFIX",
        ]
    ):
        raise ValueError("正式生产交付禁止使用测试或演练存储前缀")
    for key, suffix in [
        ("IAM_BASE_URL", "/iam/v1"),
        ("IAM_PUBLIC_WEB_URL", ""),
        ("IAM_APP_URL", "/work"),
        ("IAM_CALLBACK_URL", "/work/sso/callback"),
        ("IAM_ISSUER_URL", ""),
    ]:
        if environment.get(key) != gateway + suffix:
            raise ValueError(key + " 必须与生产平台网关的公开路径一致")
    if config.get("source_layout") != "current-v073":
        raise ValueError("只交付全新或已完成旧文件布局迁移的 v0.7.3 环境；禁止自动绕过历史停写证明")
    if config.get("storage_migration") not in ["fresh", "copy-owned"]:
        raise ValueError("storage_migration 必须明确为 fresh 或 copy-owned")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", config.get("source_milvus_db", "")):
        raise ValueError("source_milvus_db 必须明确指定")
    proxy = urlsplit(config["minio_proxy_url"])
    if (
        proxy.scheme != "http"
        or not proxy.hostname
        or proxy.username
        or proxy.path.rstrip("/")
        or proxy.query
        or proxy.fragment
    ):
        raise ValueError("minio_proxy_url 必须为当前客户端支持的 HTTP MinIO API 地址，不能带凭据或路径")
    if config["minio_proxy_url"].rstrip("/") != environment["MINIO_URI"].rstrip("/"):
        raise ValueError("Web MinIO 代理与后台 MINIO_URI 必须指向同一实例")
    for key, schemes in [
        ("POSTGRES_URL", ["postgresql", "postgresql+asyncpg", "postgresql+psycopg"]),
        ("REDIS_URL", ["redis", "rediss"]),
        ("MILVUS_URI", ["http", "https"]),
        ("NEO4J_URI", ["bolt", "bolt+s", "neo4j", "neo4j+s"]),
    ]:
        address = urlsplit(environment[key])
        if address.scheme not in schemes or not address.hostname or address.hostname in ["localhost", "127.0.0.1"]:
            raise ValueError("外置存储地址不合法或使用了容器回环地址：" + key)
    platform_root = server["host_data_root"]
    if not platform_root.startswith("/") or any(c in platform_root for c in ["..", "$", ":", "\n", " "]):
        raise ValueError("host_data_root 必须为平台网关持久化根的绝对目录")
    bucket_names = {
        "documents": environment.get(
            "MINIO_DOCUMENT_BUCKET",
            environment["MINIO_BUCKET_PREFIX"] + "-knowledgebases",
        ),
        "images": environment.get("MINIO_IMAGE_BUCKET", environment["MINIO_BUCKET_PREFIX"] + "-kb-images"),
        "public": environment.get("MINIO_PUBLIC_BUCKET", environment["MINIO_BUCKET_PREFIX"] + "-public"),
    }
    if any(
        name in {"knowledgebases", "kb-images", "knowledge", "public"}
        or re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name) is None
        for name in bucket_names.values()
    ):
        raise ValueError("物理桶名不合法")
    if bucket_names["public"] in {bucket_names["documents"], bucket_names["images"]}:
        raise ValueError("公开桶不能复用私有桶")
    config["_minio_prefix"] = environment["MINIO_BUCKET_PREFIX"]
    config["_public_bucket"] = bucket_names["public"]
    profile = environment.get("SANDBOX_RUNTIME_PROFILE", "core")
    if profile not in ["core", "browser", "full"]:
        raise ValueError("SANDBOX_RUNTIME_PROFILE 必须为 core/browser/full")
    config["_sandbox_runtime_profile"] = profile


def desktop_artifacts():
    """读取下载页拥有的安装包元数据，拒绝交付页面存在而文件缺失的目录。"""
    source = (APP / "web/src/content/downloads.js").read_text()
    objects = re.findall(r'\{\s*"name"[\s\S]+?\n\}', source)
    artifacts = [json.loads(obj.replace("appPath(", "").replace(")", "")) for obj in objects]
    result = [{k: item[k] for k in ["filename", "version", "bytes", "sha256"]} for item in artifacts]
    if len(result) != 4 or any(
        Path(a["filename"]).name != a["filename"] or not re.fullmatch(r"[A-Za-z0-9_.-]+", a["version"]) for a in result
    ):
        raise ValueError("下载页必须提供四个可定位的桌面安装包")
    return result


def render_instructions(config, manifest, *, operator=False):
    """运维说明只生成真实路径、已发布版本和经过相同 Compose 流程验证的命令。"""
    server = config["server"]
    root = server["host_data_bind_root"].rstrip("/")
    app = root + "/jingwork"
    gateway = server["host_gateway_service_name"]
    gateway_root = server["host_data_root"].rstrip("/")
    doc = f"""JingWork 生产部署操作说明
版本：{manifest["tag"]}
目标平台：Linux amd64；Docker Engine >= 28，Docker Compose >= 2.33.1。
生产入口：{server["host_gateway_url"]}/work/
镜像仓库：{REGISTRY}（平台已配置仓库访问权限与 HTTP 私仓信任）。

一、交付前置条件（打包人员和平台负责人交接时核实）
生产权威配置已写实；文件夹含私有 secrets，禁止上传公开仓库。
平台网络 {server["host_docker_network"]}、外部 PostgreSQL/Redis/MinIO/Milvus/Neo4j、IAM work 回调登记和 TLS 网关已就绪。
业务容器不发布宿主机公网端口，统一经平台网关访问。跨系统 API 与 SSO 使用公开平台网关地址。
生产主机和构建机为 Linux amd64。沙盒运行镜像与业务镜像均已发布到私仓，Compose 使用固定 tag 和 digest。
支持全新部署和已完成历史文件布局迁移的 v0.7.3 环境，不支持直接从 v0.7.1 旧目录升级。
升级前须有一致性备份及停写窗口；需要存量迁移时由打包负责人把 storage_migration 设为 copy-owned，
并审核图谱与其他系统的知识库归属。fresh 会拒绝迁移旧对象。

二、运维只做以下三类动作
1. 复制文件到 root-bind
将本 release 中 jingwork 目录复制到 {app}。
平台片段已包含在 jingwork/platform/aim-work.locations.inc，按第 3 步处理。
升级时合并覆盖代码配置和 downloads；保留 jingwork/state 全部既有数据。禁止删除、清空或覆盖已有 state 内容。
复制工具必须保留隐藏文件与目录；secrets/runtime.env 和 secrets/provisioner.env 必须保持 0600，交付目录仅授权人员可读。
不需要复制源码、安装 Python/Node、执行 docker build/docker load、编辑环境变量或进入容器。

2. 执行 Compose 命令
首次启动：
cd {app}
docker compose -f compose.yaml up -d --wait --wait-timeout 600

正常停止（保留全部持久数据）：
cd {app}
docker compose -f compose.yaml down

升级：先用旧目录中的 compose.yaml 执行 down；再复制新 release 的配置和下载文件并保留 state；最后按上面的 up 命令启动。
启动会自动拉取固定版本镜像，初始化绑定目录权限和数据库 Schema，处理已明确授权的存储初始化/迁移。
初始化成功后才启动 API、Worker、Web 和沙盒管理服务。
initialize 容器退出码 0 为正常。任何初始化失败都会阻止业务启动，up --wait 必须返回成功才能交接。
Compose 停止沙盒管理服务前自动回收其管理的动态沙盒；回收失败时停止交接并保留日志。
禁止 down -v、docker volume prune、删除 state，禁止同时启动两套写入相同生产数据的服务。

3. 必要时调整平台网关的本系统 include 块，并校验后 reload
将 {app}/platform/aim-work.locations.inc 的内容复制到
{gateway_root}/aim_gtw_gateway/conf.d/aim-work.locations.inc，仅更新本系统片段。
平台站点宿主机文件：{gateway_root}{server["host_gateway_service_config"]}
在 HTTPS server 块中、fallback 块之前，保持以下 work 块恰好一份：
    # aim:begin:work
    include /etc/nginx/conf.d/aim-work.locations.inc;
    # aim:end:work
仅维护本块和 aim-work.locations.inc；禁止覆盖整份 aim.conf 或修改其他子系统路由。
容器重建后 IP 可能变化，即使片段内容未变化，也要在服务成功启动后执行：
docker exec {gateway} nginx -t
docker exec {gateway} nginx -s reload
只有 nginx -t 成功才能执行 reload。网关容器需已接入 {server["host_docker_network"]}。

三、人工验收（通过浏览器操作）
打开 {server["host_gateway_url"]}/work/ 和 /work/download，确认页面、四个平台下载与 IAM 统一登录正常。
用获授权账户进入后台，确认企业模型、MCP、技能和知识库可见范围正确；创建临时智能体并开始对话。
验证消息流式显示、一次工具调用和一个生成文件的下载；刷新页面后会话与文件仍可访问。
如使用本地知识库，上传测试文档并完成入库、检索、立即删除文件、删除知识库；确认私有图片不能匿名访问。
人工账户与模型权限由平台负责人提供。仅容器 healthy 不能代替业务验收，未执行的项目必须如实记录。

四、失败与回滚
up 返回非零时禁止强行绕过 initialize 或修改 Schema 版本。保留 state/deployment 的扫描与迁移记录，交由研发核对。
配置级回滚：先 down，再复制留存的上一版本配置和 secrets（保留 state），再执行相同 up 命令，成功后 nginx -t 和 reload。
已发生 Schema 或存量迁移、新版本已经接收写入时，禁止仅换回旧镜像；由研发基于成套备份和迁移记录恢复一致状态。
不要覆盖稳定的 JWT、API Key 派生与 provisioner 密钥；更换这些值会影响会话、用户 Key 或运行中的沙盒。

五、证据与清理
release-manifest.json 记录源码摘要、版本及 Registry 镜像摘要；SHA256SUMS 记录所有交付文件摘要。
本交付目录不含源码树或临时 tgz。验收通过后删除额外上传的 staging、源码或压缩包。
保留运行 bind 文件、业务数据、镜像和受保护回滚备份。
本说明为 UTF-8 无 BOM、LF。正式生产配置和验收结果由交接负责人签收。
"""

    if operator:
        doc = doc.replace("JingWork 生产部署操作说明", "JingWork 生产正式交付包部署说明（运维填写配置版）", 1)
        doc = doc.replace(
            "生产权威配置已写实；文件夹含私有 secrets，禁止上传公开仓库。",
            "本包已包含全部部署文件。运维先填写下方占位符，随后复制并启动；文件夹含私有 secrets，禁止上传公开仓库。",
        )
        doc = doc.replace("二、运维只做以下三类动作", "二、填写配置后执行部署")
        doc = doc.replace(
            "不需要复制源码、安装 Python/Node、执行 docker build/docker load、编辑环境变量或进入",
            "不需要复制源码、安装 Python/Node、执行 docker build/docker load或进入",
        )
        guide = """部署前由运维填写 jingwork/secrets/runtime.env 中的 CHANGE_ME_*：
runtime.env 使用 Compose raw 格式：值不加外层引号，$ 按字面保留。
POSTGRES_URL：填写主机、端口及 work_prod 密码；PostgreSQL 和 Redis URL 中特殊密码须百分号编码。
REDIS_URL：填写生产主机/密码/库号；无密码时删除 :密码@ 部分。
NEO4J_PASSWORD、MINIO_ACCESS_KEY、MINIO_SECRET_KEY：填写生产凭据。
IAM_*：填写真实生产网关域名、客户端ID/密钥、服务Key、租户ID（UUID）、租户编码和已登记子系统编码。
五处网关地址分别为网关根、/iam/v1、/work、/work/sso/callback和issuer根，保持同一域名。
MILVUS_TOKEN：有鉴权则填写，无鉴权可留空；核实已给出的存储地址与 work_prod/work-prod 名称。
JWT_SECRET_KEY、API_KEY_DERIVATION_SECRET、SANDBOX_PROVISIONER_TOKEN 已生成，直接保留；升级须复用旧密钥。
如需替换 SANDBOX_PROVISIONER_TOKEN，secrets/runtime.env 与 secrets/provisioner.env 必须使用同一个值。
不要把后台/IAM/数据库密钥写进 config/sandbox.env；它只供不含凭据的沙盒环境配置。
如变更 MinIO 地址，同时更新 config/web.conf.template 中该地址；公开桶独立使用 work-prod-public。
默认业务根 /datas/root-bind、平台网关根 /datas/docker、网络 aim_net。
如调整业务根，须同步 compose.yaml 的全部 bind 路径、provisioner.environment 与 runtime.env 中的
DOCKER_USER_DATA_HOST_PATH、DOCKER_SKILL_PROJECTIONS_HOST_PATH；可按旧业务根路径做一致替换。
平台网络如调整，同步 compose.yaml 的 networks.platform.name；网关根及本文路径也须同步核实。
修改配置后无需重新构建或重新打包，直接按下方 Compose 命令启动。
initialize 会在执行迁移前检查必填占位符，未填写时明确报错且阻止业务服务启动。
配置填写会改变 secrets 的摘要，SHA256SUMS 用于核对交付原件；填写后的秘密配置请另行安全备份。

"""
        doc = doc.replace("一、交付前置条件", guide + "一、交付前置条件", 1)
    return doc


def snapshot_source(context):
    """只采集实际源码与锁文件，排除环境文件、缓存、临时包和宿主依赖。"""
    paths = subprocess.check_output(
        [
            "git",
            "-C",
            str(ROOT),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "admin/jingwork/backend",
            "admin/jingwork/web",
            "admin/jingwork/docker",
        ],
        text=True,
    ).split("\0")
    manifest = []
    for path in sorted(set(paths)):
        if not path:
            continue
        relative = Path(path).relative_to("admin/jingwork")
        if any(
            part
            in [
                "node_modules",
                ".venv",
                "__pycache__",
                ".tmp",
                ".temp",
                "tmp",
                "temp",
                ".backup",
                "backup",
                "test",
                "tests",
                "dist",
                "volumes",
            ]
            or part.startswith(".env")
            for part in relative.parts
        ):
            continue
        source = ROOT / path
        if not source.is_file():
            continue
        if source.is_symlink():
            raise ValueError("构建上下文禁止源码软链接：" + path)
        destination = context / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        manifest.append({"path": str(relative), "sha256": file_hash(destination)})
    for source in sorted((ROOT / "deploy/prod/runtime").glob("*.py")):
        destination = context / "production-runtime" / source.name
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, destination)
        manifest.append(
            {
                "path": str(destination.relative_to(context)),
                "sha256": file_hash(destination),
            }
        )
    if not manifest:
        raise ValueError("构建源码清单为空")
    for name in [".dockerignore"]:
        shutil.copyfile(APP / name, context / name)
    gateway_source = APP / "deploy/nginx/aim-work.locations.inc"
    destination = context / "deploy/nginx/aim-work.locations.inc"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(gateway_source, destination)
    manifest.append(
        {
            "path": "deploy/nginx/aim-work.locations.inc",
            "sha256": file_hash(destination),
        }
    )
    for path in context.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        elif path.is_file():
            path.chmod(0o755 if path.suffix == ".sh" else 0o644)
    return {
        "sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
        "files": manifest,
    }


class Registry:
    """直接读取平台 HTTP Registry，错误必须可见，不能把鉴权失败当成空仓库。"""

    def request(self, path, method="GET"):
        """返回 Registry 协议结果，404 仅表示指定仓库或 tag 不存在。"""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        request = urllib.request.Request(
            "http://" + REGISTRY + "/v2/" + path,
            method=method,
            headers={"Accept": ACCEPT},
        )
        try:
            return opener.open(request, timeout=30)
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise

    def tags(self, repository):
        """读取完整 tag 列表，分页由 Registry Link 头驱动。"""
        path = repository.split("/", 1)[1] + "/tags/list?n=1000"
        result = []
        while path:
            response = self.request(path)
            if response is None:
                return result
            with response:
                result.extend(json.load(response).get("tags") or [])
                link = response.headers.get("Link")
            path = link.split("<", 1)[1].split(">", 1)[0].removeprefix("/v2/") if link else None
        return result

    def digest(self, repository, tag):
        """Registry 已发布清单摘要是交付镜像的权威值。"""
        response = self.request(repository.split("/", 1)[1] + "/manifests/" + tag, "HEAD")
        if response is None:
            return None
        with response:
            digest = response.headers["Docker-Content-Digest"]
        if not digest or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("Registry 没有返回有效镜像摘要")
        return digest


def reserve_tag(directory, version, registry, day=None):
    """持锁调用，以 Registry 和已消费本地序号的较大值分配新版本。"""
    day = day or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%y%m%d")
    prefix = version + "." + day + "."
    occupied = [
        int(tag[len(prefix) :])
        for repository in REPOSITORIES.values()
        for tag in registry.tags(repository)
        if tag.startswith(prefix) and tag[len(prefix) :].isdigit()
    ]
    path = directory / "versions.json"
    counters = json.loads(path.read_text()) if path.exists() else {}
    sequence = max([counters.get(prefix, 0), *occupied]) + 1
    counters[prefix] = sequence
    write_json(path, counters)
    return prefix + str(sequence)


@contextmanager
def build_lock(directory):
    """同一发布构建机的构建从分配序号到推送完成都串行执行。"""
    with (directory / "build.lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def publish_image(role, tag, registry):
    """推送前拒绝已有 tag，推送后同时回读 Registry 与 Docker 镜像摘要。"""
    repository = REPOSITORIES[role]
    if registry.digest(repository, tag):
        raise ValueError("镜像 tag 已存在，禁止覆盖：" + repository + ":" + tag)
    image = repository + ":" + tag
    push = ["skopeo", "copy", "--dest-tls-verify=false", "--format", "v2s2"]
    authentication = Path(os.environ.get("DOCKER_CONFIG", str(Path.home() / ".docker"))) / "config.json"
    if authentication.is_file():
        push.extend(["--authfile", str(authentication)])
    run_logged(
        push + ["docker-daemon:" + image, "docker://" + image],
        APP / ".tmp" / f"{tag}-{role}-push.log",
    )
    digest = registry.digest(repository, tag)
    local = json.loads(subprocess.check_output(["docker", "image", "inspect", image], text=True))[0]
    response = registry.request(repository.split("/", 1)[1] + "/manifests/" + tag)
    if response is None:
        raise ValueError("推送后 Registry 清单不存在")
    with response:
        remote = json.load(response)
    configuration = registry.request(repository.split("/", 1)[1] + "/blobs/" + remote["config"]["digest"])
    if configuration is None:
        raise ValueError("Registry 镜像配置不存在")
    with configuration:
        config_bytes = configuration.read()
    if "sha256:" + hashlib.sha256(config_bytes).hexdigest() != remote["config"]["digest"]:
        raise ValueError("Registry 配置字节与摘要不符")
    config = json.loads(config_bytes)
    fields = ["User", "Env", "Cmd", "Entrypoint", "WorkingDir", "Labels"]
    if (
        not digest
        or any(config["config"].get(key) != local["Config"].get(key) for key in fields)
        or config["rootfs"]["diff_ids"] != local["RootFS"]["Layers"]
        or config["architecture"] != local["Architecture"]
    ):
        raise ValueError("推送后的配置、文件层或架构与本地构建镜像不一致")
    run_logged(
        ["docker", "pull", repository + ":" + tag + "@" + digest],
        APP / ".tmp" / f"{tag}-{role}-pull.log",
    )
    return {
        "tag": tag,
        "digest": digest,
        "reference": image + "@" + digest,
        "kind": "derived-upstream" if role == "sandbox" else "built-from-source",
    }


def validate_manifest(manifest, registry):
    """交付只能引用四个同版本且仍能从指定私仓读取的镜像。"""
    if (
        manifest.get("registry") != REGISTRY
        or manifest.get("platform") != "linux/amd64"
        or set(manifest["images"]) != set(REPOSITORIES)
    ):
        raise ValueError("构建清单的 Registry、平台或镜像范围非法")
    if not re.fullmatch(re.escape(manifest["version"]) + r"\.\d{6}\.[1-9]\d*", manifest["tag"]):
        raise ValueError("生产 tag 不符合 version.YYMMDD.sequence")
    for role, item in manifest["images"].items():
        digest = registry.digest(REPOSITORIES[role], manifest["tag"])
        expected = REPOSITORIES[role] + ":" + manifest["tag"] + "@" + str(digest)
        if not digest or item["tag"] != manifest["tag"] or item["digest"] != digest or item["reference"] != expected:
            raise ValueError("交付镜像未发布或摘要不符：" + role)


def validate_sources(manifest):
    """构建后源码变更必须重新构建，不能混合两个版本的页面、路由和交付文件。"""
    for item in manifest["source"]["files"]:
        relative = Path(item["path"])
        path = (
            ROOT / "deploy/prod/runtime" / relative.name
            if relative.parts[0] == "production-runtime"
            else APP / relative
        )
        if not path.is_file() or file_hash(path) != item["sha256"]:
            raise ValueError("源码在镜像构建后发生变化，请构建新版本：" + item["path"])
    with tempfile.TemporaryDirectory(prefix="jingwork-source-check-") as directory:
        current = snapshot_source(Path(directory))
    if current["files"] != manifest["source"]["files"]:
        raise ValueError("源码在镜像构建后新增、删除或改变，请构建新版本")


def read_environment(path):
    """读取打包侧私有 env，不进行 shell 执行或变量展开。"""
    result = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.removeprefix("export ").partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in result:
            raise ValueError("私有环境文件存在非法或重复键")
        value = value.strip()
        if value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0]
        if "\n" in value or "\r" in value:
            raise ValueError("运行配置不允许多行值：" + key)
        result[key] = value
    return result


def run_logged(command, path, env=None):
    """将构建输出留在开发侧临时目录，错误携带日志路径且停止发布。"""
    print("执行：" + " ".join(command[:3]), flush=True)
    with path.open("w") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, env=env, check=False)
    if result.returncode:
        raise RuntimeError("构建或推送失败，请查看：" + str(path))


def file_hash(path):
    """流式计算交付文件摘要。"""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    """同目录原子替换私有 JSON，避免半写版本计数或交付清单。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".release-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


if __name__ == "__main__":
    main()
