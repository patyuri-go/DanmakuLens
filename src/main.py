"""HTTP 服务唯一启动入口：读取并校验 config.json，然后注入 http_server。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Sequence

from http_server import run_server

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"
_REQUIRED_KEYS = {"host", "port"}


def resolve_config_path(argv: Sequence[str]) -> Path:
    """解析唯一可选命令行参数：配置文件路径（默认仓库根 config.json）。"""
    if len(argv) > 1:
        raise ValueError("只接受一个可选参数：配置文件路径")
    if not argv:
        return _DEFAULT_CONFIG_PATH
    raw = argv[0]
    if raw.startswith("-"):
        raise ValueError(f"未知选项: {raw}")
    return Path(raw).expanduser()


def load_config(path: str | Path) -> tuple[str, int]:
    """严格读取并校验配置文件，返回 ``(host, port)``。"""
    config_path = Path(path)
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"无法读取配置文件 {config_path}: {exc}") from exc
    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"配置文件不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("配置文件根必须是 JSON 对象")

    keys = set(payload)
    if keys != _REQUIRED_KEYS:
        missing = sorted(_REQUIRED_KEYS - keys)
        extra = sorted(keys - _REQUIRED_KEYS)
        details = []
        if missing:
            details.append(f"缺少键 {missing}")
        if extra:
            details.append(f"多余键 {extra}")
        raise ValueError("配置文件键不合法：" + "，".join(details))

    host = payload["host"]
    port = payload["port"]
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host 必须是非空字符串")
    if (
        isinstance(port, bool)
        or not isinstance(port, int)
        or not (1 <= port <= 65535)
    ):
        raise ValueError("port 必须是 1-65535 的整数")
    return host, port


def main(argv: Sequence[str] | None = None) -> int:
    """程序入口，返回进程退出码。"""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        config_path = resolve_config_path(args)
        host, port = load_config(config_path)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    try:
        run_server(host, port)
    except OSError as exc:
        print(f"错误: 无法启动 HTTP 服务: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
