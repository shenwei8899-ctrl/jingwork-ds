#!/usr/bin/env python3
"""在独立数据环境按交付 TXT 的复制、Compose、网关步骤演练，不改现有测试或生产实例。"""

import argparse
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

SPEC = importlib.util.spec_from_file_location("prod_release", Path(__file__).parents[1] / "release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def main():
    """平台依赖由独立 fixture 提供，业务服务始终消费原样生成的交付文件。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--downloads-dir", type=Path, required=True)
    parser.add_argument("--login-file", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if args.work_dir.exists():
        raise RuntimeError("演练目录必须全新，禁止复用运行中的业务目录")
    occupied = subprocess.check_output(
        [
            "docker",
            "ps",
            "-aq",
            "--filter",
            "label=com.docker.compose.project=jingwork-prod",
        ],
        text=True,
    ).strip()
    if occupied:
        raise RuntimeError("本机已存在 jingwork-prod 项目，禁止覆盖")
    args.work_dir.mkdir(parents=True, mode=0o700)
    identifier = uuid.uuid4().hex[:12]
    network = "jwqa-" + identifier
    pg_name, redis_name, gateway_name = (
        network + "-pg",
        network + "-redis",
        network + "-gateway",
    )
    manifest = json.loads(args.manifest.read_text())
    api_image = manifest["images"]["api"]["reference"]
    source = json.loads(subprocess.check_output(["docker", "inspect", "jingwork-test-jingwork-api-1"], text=True))[0]
    original_container_id = source["Id"]
    env = dict(s.split("=", 1) for s in source["Config"]["Env"] if "=" in s)
    gateway_url = env["IAM_PUBLIC_WEB_URL"].rstrip("/")
    public_host = gateway_url.split("://", 1)[1]
    pg_password = secrets.token_urlsafe(32)
    prefix = "jwqa_" + identifier
    bucket_prefix = "jwqa-" + identifier
    env.update(
        {
            "POSTGRES_URL": "postgresql+asyncpg://work_prod:" + pg_password + "@" + pg_name + ":5432/work_prod",
            "REDIS_URL": "redis://" + redis_name + ":6379/0",
            "YUXI_INSTANCE_ID": "jwqa-" + identifier,
            "MINIO_BUCKET_PREFIX": bucket_prefix,
            "MINIO_DOCUMENT_BUCKET": bucket_prefix + "-private",
            "MINIO_IMAGE_BUCKET": bucket_prefix + "-private",
            "MINIO_PUBLIC_BUCKET": bucket_prefix + "-public",
            "MILVUS_DB": prefix,
            "MILVUS_COLLECTION_PREFIX": prefix,
            "NEO4J_LABEL_PREFIX": prefix,
            "SANDBOX_RUNTIME_PROFILE": "core",
            "JWT_SECRET_KEY": secrets.token_urlsafe(48),
            "API_KEY_DERIVATION_SECRET": secrets.token_urlsafe(48),
            "SANDBOX_PROVISIONER_TOKEN": secrets.token_urlsafe(48),
        }
    )
    env["NO_PROXY"] = (
        env.get("NO_PROXY", "")
        + ","
        + ",".join([public_host, pg_name, redis_name, "fixture-model", "sandbox-provisioner"])
    )
    env["no_proxy"] = env["NO_PROXY"]
    private_env = args.work_dir / "runtime.private.env"
    private_env.write_text("".join(k + "=" + v + "\n" for k, v in sorted(env.items())))
    private_env.chmod(0o600)
    bind_root = args.work_dir / "root-bind"
    platform_root = args.work_dir / "platform"
    config = {
        "server": {
            "host_data_bind_root": str(bind_root),
            "host_data_root": str(platform_root),
            "host_gateway_url": gateway_url,
            "host_docker_network": network,
            "host_gateway_service_name": gateway_name,
            "host_gateway_service_config": "/aim_gtw_gateway/conf.d/aim.conf",
        },
        "environment_file": str(private_env),
        "downloads_dir": str(args.downloads_dir),
        "minio_proxy_url": env["MINIO_URI"],
        "source_layout": "current-v073",
        "storage_migration": "fresh",
        "source_milvus_db": "default",
    }
    config_file = args.work_dir / "config.private.json"
    release.write_json(config_file, config)
    fixture = platform_root / "aim_gtw_gateway/conf.d"
    fixture.mkdir(parents=True)
    (fixture / "aim.conf").write_text("""server {
    listen 443 ssl;
    ssl_certificate /ssl/cert.pem;
    ssl_certificate_key /ssl/key.pem;
    location /iam/ {
        proxy_pass https://192.168.150.37/iam/;
        proxy_set_header Host xxh-test.hnjing.com;
        proxy_ssl_server_name on;
        proxy_ssl_name xxh-test.hnjing.com;
        proxy_http_version 1.1;
    }
    # aim:begin:fallback
    location = / { return 200 "isolated platform fixture"; }
    # aim:end:fallback
}
""")
    fixtures = []
    app_command = ["docker", "compose", "-f", str(bind_root / "jingwork/compose.yaml")]
    app_started = False
    try:
        subprocess.run(
            ["docker", "network", "create", network],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                pg_name,
                "--network",
                network,
                "-e",
                "POSTGRES_USER=work_prod",
                "-e",
                "POSTGRES_DB=work_prod",
                "-e",
                "POSTGRES_PASSWORD=" + pg_password,
                "postgres:16.6-alpine",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        fixtures.append(pg_name)
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                redis_name,
                "--network",
                network,
                "redis:7-alpine",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        fixtures.append(redis_name)
        for attempt in range(60):
            result = subprocess.run(
                [
                    "docker",
                    "exec",
                    pg_name,
                    "pg_isready",
                    "-U",
                    "work_prod",
                    "-d",
                    "work_prod",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if result.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("演练 PostgreSQL 未就绪")
        platform_image = json.loads(subprocess.check_output(["docker", "inspect", "aim_gtw_gateway"], text=True))[0][
            "Config"
        ]["Image"]
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                gateway_name,
                "--network",
                network,
                "--network-alias",
                public_host,
                "-v",
                str(fixture) + ":/etc/nginx/conf.d:ro",
                "-v",
                "/datas/docker/aim_gtw_gateway/ssl/hnjing.com_ca.crt:/ssl/cert.pem:ro",
                "-v",
                "/datas/docker/aim_gtw_gateway/ssl/hnjing.com.key:/ssl/key.pem:ro",
                platform_image,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        fixtures.append(gateway_name)
        model_name = network + "-model"
        model_source = Path(__file__).with_name("rehearsal_model.py")
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--name",
                model_name,
                "--network",
                network,
                "--network-alias",
                "fixture-model",
                "-v",
                str(model_source) + ":/fixture-model.py:ro",
                "--entrypoint",
                "python",
                api_image,
                "/fixture-model.py",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        fixtures.append(model_name)
        external_name = network + "-other-sandbox"
        external_id = subprocess.check_output(
            [
                "docker",
                "run",
                "-d",
                "--name",
                external_name,
                "--network",
                network,
                "--label",
                "app=yuxi-sandbox",
                "--label",
                "managed-by=yuxi-sandbox-provisioner",
                "--label",
                "sandbox-id=external-fixture",
                "--entrypoint",
                "python",
                api_image,
                "-c",
                "import time;time.sleep(3600)",
            ],
            text=True,
        ).strip()
        fixtures.append(external_name)
        # 构建侧生成交付；随后仅使用交付目录，不向运行实例补代码或补配置。
        output = args.work_dir / "release"
        release.package_release(SimpleNamespace(manifest=args.manifest, config=config_file, output=output))
        shutil.copytree(output / "jingwork", bind_root / "jingwork", copy_function=shutil.copy2)
        for original in (output / "jingwork").rglob("*"):
            if original.is_file():
                copied = bind_root / "jingwork" / original.relative_to(output / "jingwork")
                assert release.file_hash(original) == release.file_hash(copied), "复制后的交付文件摘要不一致"
        app_started = True
        logged(
            app_command + ["up", "-d", "--wait", "--wait-timeout", "600"],
            args.work_dir / "first-up.log",
        )
        # 完全按 TXT 的第 3 步维护 inc 与 include，保留平台其他片段。
        shutil.copyfile(
            bind_root / "jingwork/platform/aim-work.locations.inc",
            fixture / "aim-work.locations.inc",
        )
        site = fixture / "aim.conf"
        content = site.read_text().replace(
            "    # aim:begin:fallback",
            "    # aim:begin:work\n    include /etc/nginx/conf.d/aim-work.locations.inc;\n"
            "    # aim:end:work\n    # aim:begin:fallback",
        )
        site.write_text(content)
        logged(
            ["docker", "exec", gateway_name, "nginx", "-t"],
            args.work_dir / "gateway-test.log",
        )
        logged(
            ["docker", "exec", gateway_name, "nginx", "-s", "reload"],
            args.work_dir / "gateway-reload.log",
        )
        client = Path(__file__).with_name("rehearsal_client.py")
        client_config = {
            "base_url": gateway_url,
            "login": {
                **json.loads(args.login_file.read_text()),
                "tenant_id": env["IAM_TENANT_ID"],
            },
            "manifest": manifest,
            "source_environment": {
                k: env[k]
                for k in [
                    "MINIO_BUCKET_PREFIX",
                    "MINIO_DOCUMENT_BUCKET",
                    "MINIO_IMAGE_BUCKET",
                    "MINIO_PUBLIC_BUCKET",
                    "MILVUS_DB",
                    "MILVUS_COLLECTION_PREFIX",
                    "NEO4J_LABEL_PREFIX",
                ]
            },
        }
        client_file = args.work_dir / "client.private.json"
        release.write_json(client_file, client_config)
        logged(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                network,
                "-v",
                str(client) + ":/client.py:ro",
                "-v",
                str(client_file) + ":/config.json:ro",
                "-v",
                str(args.work_dir) + ":/evidence",
                "--user",
                "0:0",
                "--entrypoint",
                "python",
                api_image,
                "/client.py",
            ],
            args.work_dir / "client-first.log",
        )
        # down/up 不修改交付文件；持久文件和数据库在第二次启动后回读。
        marker = bind_root / "jingwork/state/threads/deployment-persistence.txt"
        marker.write_text("production-compose-persistence-" + identifier)
        marker.chmod(0o644)
        logged(app_command + ["down"], args.work_dir / "down.log")
        remaining = subprocess.check_output(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                "name=^/jingwork-prod-sandbox-",
                "--filter",
                "label=managed-by=yuxi-sandbox-provisioner",
            ],
            text=True,
        ).strip()
        assert not remaining, "Compose down 未回收动态沙盒"
        external = json.loads(subprocess.check_output(["docker", "inspect", external_name], text=True))[0]
        assert external["Id"] == external_id and external["State"]["Running"], "其他实例沙盒被错误停止"
        logged(
            app_command + ["up", "-d", "--wait", "--wait-timeout", "600"],
            args.work_dir / "second-up.log",
        )
        logged(
            ["docker", "exec", gateway_name, "nginx", "-t"],
            args.work_dir / "gateway-test-after-restart.log",
        )
        logged(
            ["docker", "exec", gateway_name, "nginx", "-s", "reload"],
            args.work_dir / "gateway-reload-after-restart.log",
        )
        client_config["phase"] = "after_restart"
        release.write_json(client_file, client_config)
        logged(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                network,
                "-v",
                str(client) + ":/client.py:ro",
                "-v",
                str(client_file) + ":/config.json:ro",
                "-v",
                str(args.work_dir) + ":/evidence",
                "--user",
                "0:0",
                "--entrypoint",
                "python",
                api_image,
                "/client.py",
            ],
            args.work_dir / "client-after-restart.log",
        )
        app_id = subprocess.check_output(app_command + ["ps", "-q", "jingwork-api"], text=True).strip()
        check = (
            "from pathlib import Path;assert Path('/app/user-data/deployment-persistence.txt').read_text()=="
            + repr("production-compose-persistence-" + identifier)
        )
        logged(
            ["docker", "exec", app_id, "python", "-c", check],
            args.work_dir / "bind-reread-after-restart.log",
        )
        assert marker.read_text() == "production-compose-persistence-" + identifier
        assert (
            json.loads(subprocess.check_output(["docker", "inspect", "jingwork-test-jingwork-api-1"], text=True))[0][
                "Id"
            ]
            == original_container_id
        )
        evidence = {
            "release": manifest["tag"],
            "scope": "isolated production-shape rehearsal, not the real production environment",
            "copiedDeliveryUnmodified": True,
            "firstUp": "passed",
            "downAndSecondUp": "passed",
            "dynamicSandboxesRemovedByComposeDown": "passed",
            "otherInstanceSandboxUnaffected": "passed",
            "gatewayTestAndReload": "passed",
            "persistentFileReread": "passed",
            "existingTestContainerUnchanged": True,
        }
        release.write_json(args.work_dir / "rehearsal-result.json", evidence)
        print(json.dumps(evidence, ensure_ascii=False))
    finally:
        if app_started:
            logged(app_command + ["down"], args.work_dir / "cleanup-compose.log")
        try:
            cleanup_storage(manifest, private_env, args.work_dir, network, bucket_prefix, prefix)
        finally:
            for name in reversed(fixtures):
                subprocess.run(
                    ["docker", "rm", "-fv", name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            subprocess.run(
                ["docker", "network", "rm", network],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )


def logged(command, path):
    """日志保留于受保护演练目录，不输出密码或登录回跳参数。"""
    with path.open("w") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError("演练步骤失败，日志：" + str(path))


def cleanup_storage(manifest, env_file, directory, network, bucket_prefix, prefix):
    """只清理本次随机前缀，禁止触碰既有测试及生产存储。"""
    program = """
import os
from yuxi.storage.minio import MinIOClient
from pymilvus import MilvusClient
from neo4j import GraphDatabase
prefix=os.environ['MINIO_BUCKET_PREFIX']
assert prefix.startswith('jwqa-')
c=MinIOClient()
for bucket in c.all_bucket_names():
 assert bucket.startswith(prefix+'-')
 if c.client.bucket_exists(bucket):
  for obj in c.client.list_objects(bucket,recursive=True):c.client.remove_object(bucket,obj.object_name)
  c.client.remove_bucket(bucket)
prefix=os.environ['MILVUS_DB']
assert prefix.startswith('jwqa_')
v=MilvusClient(uri=os.environ['MILVUS_URI'],token=os.environ.get('MILVUS_TOKEN',''))
try:
 if prefix in v.list_databases():
  v.use_database(prefix)
  for name in v.list_collections():v.drop_collection(name)
  v.use_database('default');v.drop_database(prefix)
finally:v.close()
g=GraphDatabase.driver(os.environ['NEO4J_URI'],auth=(os.environ['NEO4J_USERNAME'],os.environ['NEO4J_PASSWORD']))
try:
 with g.session() as s:
  query='MATCH (n) WHERE any(label IN labels(n) WHERE label STARTS WITH $prefix) DETACH DELETE n'
  s.run(query,prefix=os.environ['NEO4J_LABEL_PREFIX']+'_').consume()
finally:g.close()
"""
    with (directory / "cleanup-storage.log").open("w") as stream:
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--user",
                "0:0",
                "--network",
                network,
                "--env-file",
                str(env_file),
                "--entrypoint",
                "python",
                manifest["images"]["api"]["reference"],
                "-c",
                program,
            ],
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=False,
        )
    if result.returncode:
        raise RuntimeError("演练存储清理失败，保留清理配置供核对：" + str(directory))


if __name__ == "__main__":
    main()
