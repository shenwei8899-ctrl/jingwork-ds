"""为平台 IPv4 沙盒网络移除上游 Nginx 模板中的 IPv6 监听。"""

from pathlib import Path


def configure_templates(root: Path) -> None:
    """保留 IPv4 和所有代理规则；上游模板变更时阻止发布未经验证的镜像。"""
    for name in [
        "nginx-server-with-auth.conf",
        "nginx-server-without-auth.conf",
        "nginx-server-port-proxy.conf.template",
    ]:
        path = root / name
        lines = path.read_text().splitlines(keepends=True)
        retained = [line for line in lines if "listen ${PUBLIC_LISTEN_IPV6}:" not in line]
        if len(retained) == len(lines) or not any("listen ${PUBLIC_LISTEN_IPV4}:" in line for line in retained):
            raise ValueError("上游 IPv4/IPv6 监听模板不匹配：" + name)
        path.write_text("".join(retained))


if __name__ == "__main__":
    configure_templates(Path("/opt/gem"))
