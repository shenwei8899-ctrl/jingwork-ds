"""Compose 停止 provisioner 前收回其管理的动态沙盒。"""

import json
import os
from urllib.request import ProxyHandler, Request, build_opener


def main() -> None:
    """使用容器内凭据等待沙盒归零；失败返回非零并保留错误供运维核对。"""
    request = Request(
        "http://127.0.0.1:8002/api/sandboxes/quiesce?timeout_seconds=180",
        method="POST",
        headers={"Authorization": "Bearer " + os.environ["SANDBOX_PROVISIONER_TOKEN"]},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=210) as response:
        result = json.load(response)
    if result.get("ok") is not True:
        raise RuntimeError("沙盒回收未完成，禁止把停止操作记录为成功")
    print("动态沙盒已回收")


if __name__ == "__main__":
    main()
