"""在应用镜像中执行对象复制、PG 引用改写与对账。"""

import sys

from yuxi.storage.namespace_migration import main

if __name__ == "__main__":
    main(["minio", *sys.argv[1:]])
