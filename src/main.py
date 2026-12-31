"""HTTP 服务唯一启动入口：读取并校验 config.json，然后注入 http_server。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Sequence

import requests

from http_server import run_server

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config.json"
_REQUIRED_KEYS = {"host", "port"}
_OPTIONAL_KEYS = {"bilibili_crawler"}
_CRAWLER_KEYS = {"cookie", "cookie_file"}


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


def _parse_cookie_header(raw: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in raw.replace("\r", "\n").replace("\n", ";").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        cookies[name] = value
    return cookies


def load_config(path: str | Path) -> tuple[str, int, dict[str, str] | None]:
    """严格读取并校验配置文件，返回 ``(host, port, crawler_cookie)``。"""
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
    allowed_keys = _REQUIRED_KEYS | _OPTIONAL_KEYS
    if not _REQUIRED_KEYS <= keys or not keys <= allowed_keys:
        missing = sorted(_REQUIRED_KEYS - keys)
        extra = sorted(keys - allowed_keys)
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
    crawler = payload.get("bilibili_crawler")
    if crawler is None:
        return host, port, None
    if not isinstance(crawler, dict):
        raise ValueError("bilibili_crawler 必须是 JSON 对象")
    crawler_keys = set(crawler)
    if not crawler_keys <= _CRAWLER_KEYS:
        extra = sorted(crawler_keys - _CRAWLER_KEYS)
        raise ValueError(f"bilibili_crawler 含多余键 {extra}")
    cookie = crawler.get("cookie", "")
    if not isinstance(cookie, str):
        raise ValueError("bilibili_crawler.cookie 必须是字符串")
    cookie_file = crawler.get("cookie_file")
    if cookie_file is not None and not isinstance(cookie_file, str):
        raise ValueError("bilibili_crawler.cookie_file 必须是字符串")
    raw_cookie = cookie.strip()
    if not raw_cookie and cookie_file:
        cookie_path = Path(cookie_file).expanduser()
        if not cookie_path.is_absolute():
            cookie_path = config_path.parent / cookie_path
        try:
            raw_cookie = cookie_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"无法读取 cookie 文件 {cookie_path}: {exc}") from exc
    if not raw_cookie:
        return host, port, None
    parsed = _parse_cookie_header(raw_cookie)
    if not parsed:
        raise ValueError("bilibili_crawler.cookie 不是合法的 Cookie 字符串")
    return host, port, parsed


def build_crawler_session(cookie: dict[str, str] | None) -> requests.Session | None:
    if cookie is None:
        return None
    session = requests.Session()
    for name, value in cookie.items():
        session.cookies.set(name, value, domain=".bilibili.com")
    return session


def main(argv: Sequence[str] | None = None) -> int:
    """程序入口，返回进程退出码。"""
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        config_path = resolve_config_path(args)
        host, port, cookie = load_config(config_path)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

    session = build_crawler_session(cookie)
    try:
        run_server(host, port, session=session)
    except OSError as exc:
        print(f"错误: 无法启动 HTTP 服务: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        if session is not None:
            session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
