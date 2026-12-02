"""存储命名环境装配与公开路由的无服务验证。"""

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StorageNamespaceDeploymentTests(unittest.TestCase):
    """Web 配置校验与业务进程使用同一桶前缀。"""

    def test_web_entrypoint_rejects_invalid_and_accepts_valid_prefixes(self):
        """换行、尾连字符和空前缀均不能进入 Nginx 模板。"""
        script = ROOT / "docker/nginx/15-check-storage-prefix.sh"
        for prefix in ["", "bad_prefix", "-bad", "bad-", "a" * 41, "good\nnot-valid"]:
            with self.subTest(prefix=prefix):
                result = subprocess.run(
                    ["sh", str(script)],
                    env={**os.environ, "MINIO_BUCKET_PREFIX": prefix},
                    capture_output=True,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
        for prefix in ["a", "jingwork", "jingwork-local", "a" * 40]:
            with self.subTest(prefix=prefix):
                result = subprocess.run(
                    ["sh", str(script)],
                    env={**os.environ, "MINIO_BUCKET_PREFIX": prefix},
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0)

    def test_proxy_exposes_only_public_buckets(self):
        """私有知识库图片不因配置桶前缀而进入匿名代理。"""
        config = (ROOT / "docker/nginx/default.conf").read_text()
        self.assertIn("location /minio/${MINIO_PUBLIC_BUCKET}/", config)
        self.assertIn("location /minio/public/", config)
        self.assertIn("location /minio/ {\n        return 404;", config)
        self.assertNotIn("location /minio/${MINIO_BUCKET_PREFIX}-kb-images/", config)
        dockerfile = (ROOT / "docker/web.Dockerfile").read_text()
        self.assertIn("/etc/nginx/templates/default.conf.template", dockerfile)
        self.assertIn("/docker-entrypoint.d/15-check-storage-prefix.envsh", dockerfile)
        for name in ["docker-compose.yml", "docker-compose.prod.yml"]:
            compose = (ROOT / name).read_text()
            for key in [
                "MINIO_BUCKET_PREFIX",
                "MILVUS_DB",
                "MILVUS_COLLECTION_PREFIX",
                "NEO4J_LABEL_PREFIX",
            ]:
                self.assertIn("${" + key + ":?", compose)


if __name__ == "__main__":
    unittest.main()
