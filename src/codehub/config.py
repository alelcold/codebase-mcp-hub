"""Configuration loading (YAML) with sane defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_EXCLUDES = [
    "**/.git/**", "**/node_modules/**", "**/bower_components/**", "**/.venv/**",
    "**/venv/**", "**/__pycache__/**", "**/dist/**", "**/build/**", "**/out/**",
    "**/.next/**", "**/.nuxt/**", "**/coverage/**", "**/.cache/**", "**/.idea/**",
    "**/.vscode/**", "**/vendor/**", "**/Pods/**", "**/DerivedData/**",
    # Unity (capitalised, any depth) and Cocos Creator (root or one level deep)
    "**/Library/**", "**/Temp/**", "**/Logs/**", "**/obj/**", "**/UserSettings/**",
    "library/**", "temp/**", "local/**", "profiles/**",
    "*/library/**", "*/temp/**", "*/local/**", "*/profiles/**",
    # minified / lock / generated
    "**/*.min.js", "**/*.min.css", "**/*.map", "**/package-lock.json", "**/yarn.lock",
    "**/pnpm-lock.yaml", "**/*.meta", "**/*.prefab", "**/*.unity", "**/*.asset",
    "**/*.anim", "**/*.controller", "**/*.mat", "**/*.fire", "**/*.scene",
]

# Never indexed, never served, never grepped — regardless of config.
SECRET_PATTERNS = [
    "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.p8", "**/*.p12", "**/*.pfx",
    "**/*.keystore", "**/*.jks", "**/*.mobileprovision", "**/id_rsa*", "**/id_ed25519*",
    "**/id_ecdsa*", "**/credentials", "**/credentials.*", "**/*secret*.json",
    "**/*secret*.yaml", "**/*secret*.yml", "**/*secrets*", "**/.npmrc", "**/.pypirc",
    "**/.netrc", "**/*.kdbx", "**/service-account*.json", "**/GoogleService-Info.plist",
    "**/google-services.json", "**/.aws/**", "**/.ssh/**",
]


@dataclass
class RepoConfig:
    name: str
    path: Path
    include: list[str] = field(default_factory=lambda: ["**/*"])
    exclude: list[str] = field(default_factory=list)
    git_pull: bool = False
    description: str = ""


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    path: str = "/mcp"
    tokens_file: Path | None = None
    tokens_env: str = "CODEHUB_TOKENS"
    allowed_cidrs: list[str] = field(default_factory=lambda: ["127.0.0.0/8", "::1/128"])
    allowed_hosts: list[str] = field(default_factory=list)  # DNS-rebinding allowlist; empty = off
    expose_reindex: bool = False
    require_auth: bool = True
    max_read_lines: int = 400


@dataclass
class IndexConfig:
    max_file_kb: int = 512
    chunk_lines: int = 80
    chunk_overlap: int = 15
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))


@dataclass
class Config:
    data_dir: Path
    repos: list[RepoConfig]
    server: ServerConfig
    index: IndexConfig
    source: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "index.sqlite3"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def repo(self, name: str) -> RepoConfig:
        for r in self.repos:
            if r.name == name:
                return r
        raise KeyError(f"unknown repo: {name!r} (known: {', '.join(r.name for r in self.repos)})")


def _path(value: str, base: Path) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(value)))
    return p if p.is_absolute() else (base / p).resolve()


def load_config(path: str | os.PathLike[str] | None = None) -> Config:
    cfg_path = Path(path or os.environ.get("CODEHUB_CONFIG", "config.yaml")).expanduser().resolve()
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    base = cfg_path.parent

    s = raw.get("server", {}) or {}
    server = ServerConfig(
        host=s.get("host", "127.0.0.1"),
        port=int(s.get("port", 8765)),
        path=s.get("path", "/mcp"),
        tokens_file=_path(s["tokens_file"], base) if s.get("tokens_file") else None,
        tokens_env=s.get("tokens_env", "CODEHUB_TOKENS"),
        allowed_cidrs=list(s.get("allowed_cidrs", ["127.0.0.0/8", "::1/128"])),
        allowed_hosts=list(s.get("allowed_hosts", []) or []),
        expose_reindex=bool(s.get("expose_reindex", False)),
        require_auth=bool(s.get("require_auth", True)),
        max_read_lines=int(s.get("max_read_lines", 400)),
    )

    i = raw.get("index", {}) or {}
    index = IndexConfig(
        max_file_kb=int(i.get("max_file_kb", 512)),
        chunk_lines=int(i.get("chunk_lines", 80)),
        chunk_overlap=int(i.get("chunk_overlap", 15)),
        exclude=list(DEFAULT_EXCLUDES) + list(i.get("extra_exclude", []) or []),
    )

    repos: list[RepoConfig] = []
    seen: set[str] = set()
    for r in raw.get("repos", []) or []:
        name = str(r["name"])
        if name in seen:
            raise ValueError(f"duplicate repo name: {name}")
        seen.add(name)
        repos.append(RepoConfig(
            name=name,
            path=_path(r["path"], base),
            include=list(r.get("include", ["**/*"])),
            exclude=list(r.get("exclude", []) or []),
            git_pull=bool(r.get("git_pull", False)),
            description=str(r.get("description", "")),
        ))

    return Config(
        data_dir=_path(raw.get("data_dir", "./data"), base),
        repos=repos,
        server=server,
        index=index,
        source=cfg_path,
    )
