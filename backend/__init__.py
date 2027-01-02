"""My Anime Manager - TMDB + Bangumi integration tool for Jellyfin."""

from .version import current_version


def __getattr__(name):
    if name == "__version__":
        return current_version()
    if name == "__version_info__":
        return tuple(map(int, current_version().split(".")[:3]))
    raise AttributeError(name)
