"""TOML configuration loading and validation."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True)
class MdrConfig:
    mdr_dir: Path
    allowed_roots: tuple[Path, ...]
    db_path: Path
    source_revision: str


@dataclass(frozen=True)
class TlsConfig:
    certfile: Path
    keyfile: Path


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int
    mcp_path: str
    citation_base_url: str
    tls: TlsConfig | None
    startup_heartbeat_seconds: float | None = 30
    service_name: str = "mdr-fastmcp"


@dataclass(frozen=True)
class RetrievalConfig:
    mode: str
    default_limit: int
    max_chunk_chars: int


@dataclass(frozen=True)
class AppConfig:
    mdr: MdrConfig
    server: ServerConfig
    retrieval: RetrievalConfig


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"[{key}] must be a TOML table")
    return value


def _string(data: dict[str, Any], key: str, prefix: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{prefix}.{key} must be a nonempty string")
    return value.strip()


def _integer(data: dict[str, Any], key: str, prefix: str) -> int:
    value = data.get(key)
    if type(value) is not int:
        raise ValueError(f"{prefix}.{key} must be an integer")
    return value


def _path(value: str, base: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """Load config from an explicit path, MDR_CONFIG, or config.toml."""
    selected = config_path if config_path is not None else os.environ.get("MDR_CONFIG", "config.toml")
    path = Path(selected).expanduser().resolve()
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Cannot load config {path}: {exc}") from exc
    base = path.parent
    mdr_data = _table(data, "mdr")
    server_data = _table(data, "server")
    retrieval_data = _table(data, "retrieval")

    roots_value = mdr_data.get("allowed_roots")
    if not isinstance(roots_value, list) or not roots_value or any(
        not isinstance(root, str) or not root.strip() for root in roots_value
    ):
        raise ValueError("mdr.allowed_roots must be a nonempty list of paths")
    mdr = MdrConfig(
        mdr_dir=_path(_string(mdr_data, "mdr_dir", "mdr"), base),
        allowed_roots=tuple(_path(root, base) for root in roots_value),
        db_path=_path(_string(mdr_data, "db_path", "mdr"), base),
        source_revision=_string(mdr_data, "source_revision", "mdr"),
    )

    tls_data = server_data.get("tls")
    if tls_data is not None and not isinstance(tls_data, dict):
        raise ValueError("server.tls must be a TOML table")
    tls = None
    if tls_data is not None:
        tls = TlsConfig(
            certfile=_path(_string(tls_data, "certfile", "server.tls"), base),
            keyfile=_path(_string(tls_data, "keyfile", "server.tls"), base),
        )
    port = _integer(server_data, "port", "server")
    if not 1 <= port <= 65535:
        raise ValueError("server.port must be between 1 and 65535")
    mcp_path = _string(server_data, "mcp_path", "server")
    if not mcp_path.startswith("/") or (mcp_path != "/" and mcp_path.endswith("/")):
        raise ValueError("server.mcp_path must start with / and have no trailing /")
    citation_base_url = _string(server_data, "citation_base_url", "server").rstrip("/")
    parsed_url = urlsplit(citation_base_url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc or parsed_url.path:
        raise ValueError("server.citation_base_url must be an HTTP(S) origin")
    heartbeat = server_data.get("startup_heartbeat_seconds", 30)
    if heartbeat == "never":
        heartbeat = None
    elif type(heartbeat) not in (int, float) or not 0 < heartbeat < float("inf"):
        raise ValueError('server.startup_heartbeat_seconds must be a positive number or "never"')
    service_name = server_data.get("service_name", "mdr-fastmcp")
    if not isinstance(service_name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", service_name):
        raise ValueError("server.service_name must be 1–64 characters: letters, digits, dots, underscores or hyphens; start with a letter or digit")
    server = ServerConfig(
        host=_string(server_data, "host", "server"),
        port=port,
        mcp_path=mcp_path,
        citation_base_url=citation_base_url,
        tls=tls,
        startup_heartbeat_seconds=heartbeat,
        service_name=service_name,
    )
    mode = _string(retrieval_data, "mode", "retrieval")
    if mode != "keyword":
        raise ValueError("retrieval.mode must be 'keyword'")
    default_limit = _integer(retrieval_data, "default_limit", "retrieval")
    max_chunk_chars = _integer(retrieval_data, "max_chunk_chars", "retrieval")
    if default_limit <= 0:
        raise ValueError("retrieval.default_limit must be positive")
    if max_chunk_chars <= 0:
        raise ValueError("retrieval.max_chunk_chars must be positive")
    retrieval = RetrievalConfig(mode, default_limit, max_chunk_chars)
    return AppConfig(mdr, server, retrieval)
