"""Centralized configuration.

Resolution order (highest to lowest):
1. Runtime override (set via API PATCH /api/settings) — in-memory only
2. Persisted file (``data/settings.json``) — survives restarts
3. Hard-coded defaults

Environment variables are **only** used as a one-shot seed when
``settings.json`` does not exist (first boot).  After that they are
ignored — use the Settings UI or edit the JSON file directly.

Sensitive keys (password, api key) are masked in get_all().
"""

import logging
from pathlib import Path
from typing import Any
from pydantic import ConfigDict, Field, create_model, field_validator
from urllib.parse import urlsplit

_SENSITIVE_KEYS = {"TMDB_API_KEY", "QBITTORRENT_PASSWORD", "TVDB_API_KEY", "DEEPSEEK_API_KEY"}

_DEFAULTS: dict[str, Any] = {
    "TMDB_API_KEY": "",
    "TVDB_API_KEY": "",
    "DEEPSEEK_API_KEY": "",
    "BANGUMI_UA": "JellyfinTmdbHelper/1.0 (https://github.com)",
    "API_DELAY_MS": 600,
    "PROXY_HOST": "",
    "PROXY_PORT": 7890,
    "MEDIA_ROOT": "",
    "HARDLINK_ENABLED": False,
    "MIKAN_BASE_URL": "https://mikanani.me",
    "QBITTORRENT_URL": "http://localhost:8080",
    "QBITTORRENT_USERNAME": "admin",
    "QBITTORRENT_PASSWORD": "",
    "QBITTORRENT_SAVE_PATH": "/Media/番剧",
    "RSS_DOWNLOAD_PATH": "/Media/番剧",
    "RESOURCE_POLL_INTERVAL_MIN": 1440,
    "RSS_POLL_INTERVAL_MIN": 30,
    "RSS_EXCLUDE_PATTERNS": ["全集"],
    "RSS_PATH_TEMPLATE": "/{series_name}/Season {tvdb_season}/{series_name} S{tvdb_season:02d}E{tvdb_episode:02d}",
    "TORRENT_DOWNLOAD_PATH": "",
    "TORRENT_EXCLUDE_PATTERNS": "cds,scans,pv,cm,menu,iv,preview,mka,nced,ncop",
    "TORRENT_HARDLINK_PATH": "/Media/BD",
    "MOVIE_HARDLINK_PATH": "/Media/剧场版",
    "PREVIEW_SESSION_TTL_HOURS": 72,
    "FONTINASS_ENABLED": False,
    "FONTINASS_URL": "https://font.anibt.net",
    "FONTINASS_TIMEOUT": 180,
}

MEDIA_DIRS = {
    "RSS_DOWNLOAD_PATH": "番剧",
    "MOVIE_HARDLINK_PATH": "剧场版",
    "TORRENT_DOWNLOAD_PATH": "硬链接",
}


def media_paths(current, changes):
    """首次选择根目录时生成默认路径，之后仅跟随原有默认值。"""
    old = current.get("MEDIA_ROOT")
    root = changes.get("MEDIA_ROOT", old)
    result = {}
    for key, name in MEDIA_DIRS.items():
        value = changes.get(key, current.get(key))
        if root and (not value or (key not in changes and
                (not old or Path(value) == Path(old) / name))):
            value = str(Path(root) / name)
        result[key] = value
    return result


def download_source() -> Path:
    path = Path(_resolve("TORRENT_DOWNLOAD_PATH"))
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("启用硬链接需要有效的下载源目录")
    return path


def active_media_dirs(enabled):
    return [key for key in MEDIA_DIRS if enabled or key != "TORRENT_DOWNLOAD_PATH"]


def create_media_dirs(paths):
    for value in paths:
        if not Path(value).is_absolute() or ".." in Path(value).parts or "\x00" in value:
            raise ValueError("媒体目录必须使用有效的绝对路径")
    for value in paths:
        try:
            Path(value).mkdir(parents=True, exist_ok=True)
        except OSError:
            logging.getLogger(__name__).exception("创建媒体目录失败：%s", value)
            raise


def initialize_media_dirs():
    """首次由环境变量设置根目录时也创建媒体子目录。"""
    root = _resolve("MEDIA_ROOT")
    enabled = _resolve("HARDLINK_ENABLED")
    if root or enabled:
        create_media_dirs(([root] if root else []) + [_resolve(key) for key in active_media_dirs(enabled)])


_BOUNDED_INTS = {"RESOURCE_POLL_INTERVAL_MIN": (1, 1440), "RSS_POLL_INTERVAL_MIN": (1, 1440), "API_DELAY_MS": (0, 60000), "PROXY_PORT": (1, 65535)}
_BOUNDED_INTS["PREVIEW_SESSION_TTL_HOURS"] = (1, 720)
_BOUNDED_INTS["FONTINASS_TIMEOUT"] = (10, 600)


@field_validator("FONTINASS_URL")
def _fontinass_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.query or parsed.fragment or any(char.isspace() for char in value):
        raise ValueError("FontInAss 服务地址必须是有效的 HTTP/HTTPS 地址")
    _ = parsed.port
    return value


_SettingsModel = create_model(
    "SettingsModel",
    __config__=ConfigDict(extra="forbid", strict=True),
    __validators__={"fontinass_url": _fontinass_url},
    **{
        key: (list[str] if isinstance(default, list) else type(default), Field(default=default, ge=_BOUNDED_INTS[key][0], le=_BOUNDED_INTS[key][1]) if key in _BOUNDED_INTS else Field(default_factory=lambda value=default: list(value)) if isinstance(default, list) else Field(default=default))
        for key, default in _DEFAULTS.items()
    },
)

# Runtime overrides (set via API) — highest priority, in-memory only
_overrides: dict[str, Any] = {}

# Whether the one-shot env→file seed has been attempted
_env_seeded = False


def _ensure_env_seeded() -> None:
    """One-shot: seed settings.json from env vars if the file is missing.

    Called lazily on the first config access — avoids circular imports
    that would occur if we imported from data at module level.
    """
    global _env_seeded
    if _env_seeded:
        return
    _env_seeded = True
    try:
        from .data import init_app_settings_from_env
        init_app_settings_from_env()
    except Exception:
        pass


def _resolve(key: str) -> Any:
    """Return the effective value: override > file > default."""
    _ensure_env_seeded()
    _migrate_rss_settings()
    if key in _overrides:
        return _overrides[key]
    # Check persisted file
    try:
        from .data import get_app_settings
        file_settings = get_app_settings()
        if key in MEDIA_DIRS and file_settings.get("MEDIA_ROOT") and not file_settings.get(key):
            return str(Path(file_settings["MEDIA_ROOT"]) / MEDIA_DIRS[key])
        if key in file_settings:
            val = file_settings[key]
            default = _DEFAULTS[key]
            if isinstance(default, int) and not isinstance(val, int):
                return int(val)
            return val
    except Exception:
        pass
    return _DEFAULTS[key]


def _migrate_rss_settings() -> None:
    """Import the former RSS settings file once, without discarding it."""
    from .data import _SETTINGS_FILE, get_rss_settings, update_app_settings
    if not _SETTINGS_FILE.exists():
        return
    from .data import _load_app_settings
    if "RSS_EXCLUDE_PATTERNS" not in _load_app_settings():
        update_app_settings({"RSS_EXCLUDE_PATTERNS": get_rss_settings().get("exclude_patterns", ["全集"])})


def get_all(*, mask_sensitive: bool = True) -> dict[str, Any]:
    """Return a copy of all current config values."""
    result = {}
    for key in _DEFAULTS:
        val = _resolve(key)
        if mask_sensitive and key in _SENSITIVE_KEYS:
            val = "***" if val else ""
        result[key] = val
    return result


def update(changes: dict[str, Any]) -> dict[str, Any]:
    """Apply runtime config changes.  Persists to settings.json.

    Returns the new effective config.
    """
    from .data import update_app_settings

    cleaned: dict[str, Any] = {}
    for key, value in changes.items():
        # Never overwrite a sensitive key with an empty string (the
        # frontend sends "" for masked password fields when the user
        # didn't type anything — we treat that as "keep existing").
        if key in _SENSITIVE_KEYS and isinstance(value, str) and value in ("", "***"):
            continue
        cleaned[key] = value

    if cleaned:
        current = get_all(mask_sensitive=False)
        _SettingsModel.model_validate({**current, **cleaned})
        path_keys = cleaned.keys() & (MEDIA_DIRS.keys() | {"MEDIA_ROOT"})
        enabled = cleaned.get("HARDLINK_ENABLED", current["HARDLINK_ENABLED"])
        if path_keys or cleaned.get("HARDLINK_ENABLED"):
            for key in path_keys:
                value = cleaned[key].strip()
                cleaned[key] = str(Path(value)) if value else ""
            if "MEDIA_ROOT" in cleaned and not cleaned["MEDIA_ROOT"]:
                raise ValueError("请填写媒体根目录")
            paths = media_paths(current, cleaned)
            active = active_media_dirs(enabled)
            if enabled and not paths["TORRENT_DOWNLOAD_PATH"]:
                raise ValueError("启用硬链接需要填写下载源目录或媒体根目录")
            if "MEDIA_ROOT" in cleaned:
                path_keys.update(MEDIA_DIRS)
            cleaned.update({key: paths[key] for key in path_keys if key in paths})
            if enabled or cleaned.get("MEDIA_ROOT", current["MEDIA_ROOT"]):
                resolved = [Path(paths[key]).resolve() for key in active]
                if any(a.is_relative_to(b) for i, a in enumerate(resolved)
                       for j, b in enumerate(resolved) if i != j):
                    raise ValueError("启用的媒体目录不能相同或相互包含")
            selected = [paths[key] for key in active if key in path_keys or cleaned.get("HARDLINK_ENABLED")]
            if "MEDIA_ROOT" in cleaned:
                selected.append(cleaned["MEDIA_ROOT"])
            create_media_dirs(selected)
        update_app_settings(cleaned)
        _overrides.update(cleaned)
    return get_all()


def reset(key: str | None = None) -> None:
    """Reset overrides back to persisted-file / default values."""
    from .data import update_app_settings

    if key:
        _overrides.pop(key, None)
        update_app_settings({key: None})  # None = remove from file
    else:
        _overrides.clear()
        try:
            from .data import _APP_SETTINGS_FILE, _atomic_write
            _atomic_write(_APP_SETTINGS_FILE, "{}")
        except Exception:
            pass


# Module-level attribute access — keeps 'from .config import TMDB_API_KEY' working
def __getattr__(name: str) -> Any:
    if name.startswith("_"):
        raise AttributeError(name)
    if name in _DEFAULTS:
        return _resolve(name)
    raise AttributeError(name)
