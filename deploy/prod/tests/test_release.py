"""生产发布的版本、输入、镜像与运维目录约束。"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("production_release", Path(__file__).parents[1] / "release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class FakeRegistry:
    def tags(self, repository):
        return ["0.7.3.261128.2", "0.7.3.261127.99", "latest"]

    def digest(self, repository, tag):
        return "sha256:" + "a" * 64


def config_and_environment():
    """独立构造生产格式输入，不读取真实密钥或网络。"""
    gateway = "https://workspace.hnjing.com"
    config = {
        "server": {
            "host_data_bind_root": "/datas/root-bind",
            "host_data_root": "/datas/platform",
            "host_gateway_url": gateway,
            "host_docker_network": "aim_net",
            "host_gateway_service_name": "aim_gtw_gateway",
            "host_gateway_service_config": "/aim_gtw_gateway/conf.d/aim.conf",
        },
        "storage_migration": "fresh",
        "source_layout": "current-v073",
        "source_milvus_db": "default",
        "minio_proxy_url": "http://192.0.2.10:9000",
    }
    env = {
        key: "configured"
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
            "YUXI_INSTANCE_ID",
            "IAM_CLIENT_ID",
            "IAM_CLIENT_SECRET",
            "IAM_SERVICE_KEY",
            "IAM_TENANT_CODE",
        ]
    }
    env.update(
        {
            "JWT_SECRET_KEY": "unit-jwt-" + "a" * 32,
            "API_KEY_DERIVATION_SECRET": "unit-key-" + "b" * 32,
            "SANDBOX_PROVISIONER_TOKEN": "unit-sandbox-" + "c" * 32,
            "MINIO_BUCKET_PREFIX": "jingwork",
            "MILVUS_DB": "jingwork",
            "MILVUS_COLLECTION_PREFIX": "jingwork",
            "NEO4J_LABEL_PREFIX": "jingwork",
            "IAM_ENABLED": "true",
            "IAM_TENANT_ID": "f1819c8c-872c-4323-a1d6-417a6ce0aa30",
            "IAM_SUBSYSTEM_CODE": "1014",
            "MINIO_URI": config["minio_proxy_url"],
            "POSTGRES_URL": "postgresql+asyncpg://user:password@192.0.2.10:5432/jingwork",
            "REDIS_URL": "redis://192.0.2.10:6379/1",
            "MILVUS_URI": "http://192.0.2.10:19530",
            "NEO4J_URI": "bolt://192.0.2.10:7687",
        }
    )
    for key, suffix in [
        ("IAM_BASE_URL", "/iam/v1"),
        ("IAM_PUBLIC_WEB_URL", ""),
        ("IAM_APP_URL", "/work"),
        ("IAM_CALLBACK_URL", "/work/sso/callback"),
        ("IAM_ISSUER_URL", ""),
    ]:
        env[key] = gateway + suffix
    return config, env


def manifest():
    tag = "0.7.3.261128.3"
    digest = "sha256:" + "a" * 64
    return {
        "version": "0.7.3",
        "tag": tag,
        "registry": release.REGISTRY,
        "platform": "linux/amd64",
        "images": {
            role: {
                "tag": tag,
                "digest": digest,
                "reference": repository + ":" + tag + "@" + digest,
            }
            for role, repository in release.REPOSITORIES.items()
        },
    }


class ReleaseTests(unittest.TestCase):
    """有效输入可交付，缺配置或错误发布不能伪装成功。"""

    def test_operator_template_omits_test_iam_and_blocks_start_until_filled(self):
        config, source = config_and_environment()
        config["connections"] = {
            "postgres": {"host": "", "port": 5432, "user": "work_prod", "database": "work_prod", "password": ""},
            "redis": {"url": ""},
            "neo4j": {"uri": "bolt://192.0.2.10:7687", "username": "work_prod", "password": ""},
            "milvus": {"uri": "http://192.0.2.10:19530", "database": "work_prod", "token": ""},
            "minio": {
                "uri": "http://192.0.2.10:9000",
                "access_key": "",
                "secret_key": "",
                "bucket_prefix": "work-prod",
                "documents_bucket": "work-prod",
                "images_bucket": "work-prod",
                "public_bucket": "work-prod-public",
            },
        }
        source["IAM_CLIENT_SECRET"] = "test-secret-must-not-ship"
        operator_config, env = release.operator_environment(config, source)
        self.assertNotIn("test-secret-must-not-ship", json.dumps(env))
        self.assertIn("CHANGE_ME", env["POSTGRES_URL"])
        release.validate_production_config(operator_config, env, allow_operator_placeholders=True)
        with self.assertRaises(ValueError):
            release.validate_production_config(operator_config, env)
        spec = importlib.util.spec_from_file_location(
            "operator_check", release.ROOT / "deploy/prod/operator/validate_environment.py"
        )
        checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        with self.assertRaisesRegex(ValueError, "请先填写"):
            checker.validate(env)
        _config, filled = config_and_environment()
        checker.validate(filled)
        with self.assertRaisesRegex(ValueError, "IAM_ENABLED"):
            checker.validate({**filled, "IAM_ENABLED": "false"})
        with self.assertRaisesRegex(ValueError, "不一致"):
            checker.validate({**filled, "IAM_CALLBACK_URL": "https://workspace.hnjing.com/wrong"})
        instructions = release.render_instructions(operator_config, manifest(), operator=True)
        self.assertIn("运维填写配置版", instructions)
        self.assertNotIn("生产权威配置已写实", instructions)
        self.assertNotIn("编辑环境变量或进入", instructions)

    def test_tag_uses_registry_max_and_consumes_failed_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = release.reserve_tag(root, "0.7.3", FakeRegistry(), "261128")
            second = release.reserve_tag(root, "0.7.3", FakeRegistry(), "261128")
            self.assertEqual((first, second), ("0.7.3.261128.3", "0.7.3.261128.4"))
            self.assertEqual(
                release.reserve_tag(root, "0.7.3", FakeRegistry(), "261129"),
                "0.7.3.261129.1",
            )

    def test_invalid_config_cannot_generate_production_package(self):
        config, env = config_and_environment()
        release.validate_production_config(config, env)
        for key, bad in [
            ("IAM_CLIENT_SECRET", "CHANGE_ME"),
            ("IAM_BASE_URL", "http://iam_server:8080"),
            ("MINIO_BUCKET_PREFIX", "jingwork-test"),
            ("JWT_SECRET_KEY", "short"),
            ("IAM_ENABLED", "false"),
            ("IAM_CALLBACK_URL", "https://workspace.hnjing.com/wrong"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                release.validate_production_config(config, {**env, key: bad})
        with self.assertRaises(ValueError):
            release.validate_production_config(config, {**env, "API_KEY_DERIVATION_SECRET": env["JWT_SECRET_KEY"]})

    def test_delivery_compose_has_no_build_ports_or_runtime_placeholders(self):
        config, env = config_and_environment()
        release.validate_production_config(config, env)
        spec = release.compose_spec(config, manifest())
        self.assertEqual(spec["name"], "jingwork-prod")
        self.assertEqual(spec["networks"]["platform"]["name"], "aim_net")
        self.assertNotIn("${", json.dumps(spec))
        for name, service in spec["services"].items():
            self.assertNotIn("build", service)
            self.assertNotIn("ports", service)
            self.assertIn("@sha256:", service["image"])
            if name != "initialize":
                self.assertTrue(service["depends_on"])
        self.assertEqual(
            spec["services"]["sandbox-provisioner"]["env_file"][0]["path"],
            "./secrets/provisioner.env",
        )
        self.assertNotIn("environment", spec["services"]["initialize"])
        self.assertEqual(
            spec["services"]["sandbox-provisioner"]["pre_stop"], [{"command": ["python", "/app/quiesce.py"]}]
        )
        for secret in [env["JWT_SECRET_KEY"], env["IAM_CLIENT_SECRET"]]:
            self.assertNotIn(secret, json.dumps(spec))
        self.assertIn(
            "/datas/root-bind/jingwork/state/threads:/app/user-data",
            spec["services"]["worker"]["volumes"],
        )

    def test_sandbox_profile_and_platform_config_roots_are_preserved(self):
        config, env = config_and_environment()
        env["SANDBOX_RUNTIME_PROFILE"] = "full"
        release.validate_production_config(config, env)
        spec = release.compose_spec(config, manifest())
        self.assertEqual(
            spec["services"]["sandbox-provisioner"]["environment"]["SANDBOX_RUNTIME_PROFILE"],
            "full",
        )
        instructions = release.render_instructions(config, manifest())
        self.assertIn(
            "平台站点宿主机文件：/datas/platform/aim_gtw_gateway/conf.d/aim.conf",
            instructions,
        )
        self.assertIn("/datas/root-bind/jingwork", instructions)

    def test_registry_manifest_requires_all_four_matching_images(self):
        data = manifest()
        release.validate_manifest(data, FakeRegistry())
        data["images"]["web"]["digest"] = "sha256:" + "b" * 64
        with self.assertRaisesRegex(ValueError, "摘要"):
            release.validate_manifest(data, FakeRegistry())
        data = manifest()
        del data["images"]["sandbox"]
        with self.assertRaisesRegex(ValueError, "范围"):
            release.validate_manifest(data, FakeRegistry())

    def test_published_tag_cannot_be_overwritten(self):
        with patch.object(release, "run_logged") as run:
            with self.assertRaisesRegex(ValueError, "禁止覆盖"):
                release.publish_image("api", "0.7.3.261128.2", FakeRegistry())
            run.assert_not_called()

    def test_environment_parser_does_not_expand_or_execute(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private.env"
            path.write_text(
                'FIRST=literal$VALUE\nSECOND=literal$(command)\nTHIRD="quoted value"\nno_proxy=fixture,localhost\n'
            )
            self.assertEqual(
                release.read_environment(path),
                {
                    "FIRST": "literal$VALUE",
                    "SECOND": "literal$(command)",
                    "THIRD": "quoted value",
                    "no_proxy": "fixture,localhost",
                },
            )
            path.write_text("NO_PROXY=localhost\nno_proxy=fixture\n")
            self.assertEqual(release.read_environment(path)["no_proxy"], "fixture")
            path.write_text("KEY=one\nKEY=two\n")
            with self.assertRaisesRegex(ValueError, "重复"):
                release.read_environment(path)

    def test_public_source_snapshot_is_readable_with_private_build_umask(self):
        import os

        previous = os.umask(0o077)
        try:
            with tempfile.TemporaryDirectory() as directory:
                context = Path(directory)
                source = release.snapshot_source(context)
                self.assertTrue(source["files"])
                for path in context.rglob("*"):
                    if path.is_dir():
                        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
                    elif path.is_file():
                        self.assertTrue(path.stat().st_mode & 0o004, path)
                        self.assertFalse(path.name.startswith(".env"), path)
        finally:
            os.umask(previous)

    def test_build_source_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "owned.txt").write_text("built source")
            source = {
                "source": {
                    "files": [
                        {
                            "path": "owned.txt",
                            "sha256": release.file_hash(root / "owned.txt"),
                        }
                    ]
                }
            }
            with (
                patch.object(release, "APP", root),
                patch.object(release, "snapshot_source", return_value={"files": source["source"]["files"]}) as snapshot,
            ):
                release.validate_sources(source)
                (root / "new.txt").write_text("new build input")
                snapshot.return_value = {
                    "files": [
                        *source["source"]["files"],
                        {"path": "new.txt", "sha256": release.file_hash(root / "new.txt")},
                    ]
                }
                with self.assertRaisesRegex(ValueError, "新增"):
                    release.validate_sources(source)
                (root / "owned.txt").write_text("changed after build")
                with self.assertRaisesRegex(ValueError, "构建后"):
                    release.validate_sources(source)

    def test_configure_keeps_missing_production_credentials_explicit(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "test.env"
            source.write_text(
                "IAM_PUBLIC_WEB_URL=https://workspace.hnjing.com\nIAM_CLIENT_SECRET=existing-iam-secret\nPOSTGRES_PASSWORD=must-not-copy-db-secret\nJWT_SECRET_KEY=old-key\n"
            )
            args = SimpleNamespace(
                source_env=source,
                output=root / "production.private.json",
                downloads_dir=root,
            )
            release.configure_release(args)
            data = json.loads(args.output.read_text())
            self.assertEqual(data["connections"]["postgres"]["user"], "work_prod")
            self.assertEqual(data["connections"]["minio"]["documents_bucket"], "work-prod")
            self.assertEqual(data["connections"]["neo4j"]["uri"], "bolt://192.168.50.103:17687")
            env = release.read_environment(root / "production.private.env")
            self.assertNotIn("POSTGRES_PASSWORD", env)
            self.assertGreaterEqual(len(env["JWT_SECRET_KEY"]), 32)
            self.assertNotEqual(env["JWT_SECRET_KEY"], "old-key")
            self.assertEqual((root / "production.private.env").stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(ValueError, "postgres.host"):
                release.apply_connections(data, env)
            before = args.output.read_bytes()
            with self.assertRaisesRegex(ValueError, "禁止"):
                release.configure_release(args)
            self.assertEqual(args.output.read_bytes(), before)

    def test_sandbox_templates_keep_ipv4_and_reject_changed_upstream(self):
        spec = importlib.util.spec_from_file_location("ipv4", release.APP / "docker/sandbox-runtime/configure_ipv4.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        names = [
            "nginx-server-with-auth.conf",
            "nginx-server-without-auth.conf",
            "nginx-server-port-proxy.conf.template",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in names:
                (root / name).write_text(
                    "server {\nlisten ${PUBLIC_LISTEN_IPV4}:${PUBLIC_PORT};\n"
                    "listen ${PUBLIC_LISTEN_IPV6}:${PUBLIC_PORT};\n}\n"
                )
            module.configure_templates(root)
            for name in names:
                self.assertIn("listen ${PUBLIC_LISTEN_IPV4}", (root / name).read_text())
                self.assertNotIn("listen ${PUBLIC_LISTEN_IPV6}", (root / name).read_text())
            with self.assertRaisesRegex(ValueError, "模板不匹配"):
                module.configure_templates(root)

    def test_download_page_assets_are_complete(self):
        assets = release.desktop_artifacts()
        self.assertEqual(len(assets), 4)
        self.assertEqual({Path(a["filename"]).suffix for a in assets}, {".dmg", ".exe"})

    def test_operator_commands_do_not_require_source_build_or_extra_setup(self):
        config, env = config_and_environment()
        release.validate_production_config(config, env)
        instructions = release.render_instructions(config, manifest())
        self.assertIn(
            "docker compose -f compose.yaml up -d --wait --wait-timeout 600",
            instructions,
        )
        self.assertIn("docker compose -f compose.yaml down", instructions)
        self.assertIn("docker exec aim_gtw_gateway nginx -t", instructions)
        self.assertIn("docker exec aim_gtw_gateway nginx -s reload", instructions)
        self.assertNotIn("<", instructions)
        self.assertNotIn("\r", instructions)


if __name__ == "__main__":
    unittest.main()
