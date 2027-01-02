"""Canonical, JSON-serializable short-lived torrent preview context."""
from typing import Literal, NotRequired
from typing_extensions import TypedDict
from pydantic import ConfigDict
from .resource import ResourceCandidate
from .episode import EpisodeCatalog, EpisodeMetadata, ParsedEpisodeRef, EpisodeMapping, EpisodeMatchSource

PREVIEW_SCHEMA_VERSION = 4
PreviewFileType = Literal["video", "subtitle", "font", "audio", "other"]
PreviewFileCategory = Literal["regular", "special"]
PreviewProcessingStatus = Literal["automatic", "manual", "associate", "ignored"]
EpisodeMetadataStore = dict[str, EpisodeMetadata]


class TorrentPreviewSource(TypedDict):
    name: str
    source_path: str
    sha256: str
    resource_id: int | None


class PreviewParsedFile(TypedDict):
    file_id: str
    file_name: str
    torrent_path: str
    show_key: str
    parsed: ParsedEpisodeRef
    type: PreviewFileType
    category: PreviewFileCategory | None
    processing_status: PreviewProcessingStatus
    skip_reason: str | None


class ProviderCandidates(TypedDict):
    tmdb: list[ResourceCandidate]
    bangumi: list[ResourceCandidate]
    tvdb: list[ResourceCandidate]


class SeriesContext(TypedDict):
    __pydantic_config__ = ConfigDict(extra="forbid")
    show_key: str
    display_name: str
    bangumi_display_name: str
    media_type: str
    candidates: ProviderCandidates
    mapping_hints: list[dict[str, str | int | None]]


class PreviewContextSnapshot(TypedDict):
    schema_version: int
    torrent: TorrentPreviewSource
    parsed_files: list[PreviewParsedFile]
    series_contexts: dict[str, SeriesContext]
    episode_catalog: EpisodeCatalog
    episode_metadata: EpisodeMetadataStore
    episode_match_source: EpisodeMatchSource


class PreviewDownloadFile(TypedDict):
    __pydantic_config__ = ConfigDict(extra="forbid")
    file_id: str
    mapping: EpisodeMapping
    tmdb_movie_id: NotRequired[int]
    episode_ids: NotRequired[list[int]]
    subtitle_suffix: NotRequired[str]


class PreviewUploadedSubtitle(PreviewDownloadFile):
    stored_filename: str
    original_filename: str


class PreviewDownloadRequest(TypedDict):
    __pydantic_config__ = ConfigDict(extra="forbid")
    preview_id: str
    preview_revision: int
    files: list[PreviewDownloadFile]
    uploaded_subtitles: NotRequired[list[PreviewUploadedSubtitle]]
    resource_id: NotRequired[int]
    is_bd: NotRequired[bool]
    strategy: NotRequired[Literal["replace", "fill"]]
    conflict_revision: NotRequired[str]


class PreviewParsedFileView(TypedDict):
    file_id: str
    file_name: str
    torrent_path: str
    show_name: str
    parsed_episode: ParsedEpisodeRef
    type: PreviewFileType
    category: PreviewFileCategory | None
    processing_status: PreviewProcessingStatus
    skip_reason: str | None


class PreviewSearchEntry(SeriesContext):
    pass


class TorrentPreviewResponse(TypedDict):
    preview_id: str
    revision: int
    expires_at: str
    torrent_name: str
    resource_id: int | None
    episode_match_source: EpisodeMatchSource
    parsed_files: list[PreviewParsedFileView]
    search_results: dict[str, PreviewSearchEntry]
    episode_catalog: EpisodeCatalog


def default_episode_match_source(catalog: EpisodeCatalog) -> EpisodeMatchSource:
    """预览入口统一优先使用有剧集的 TVDB 目录，否则选择 TMDB。"""
    if any(season["episodes"] for series in catalog["tvdb"].values()
           for season in series["seasons"].values()):
        return "tvdb"
    return "tmdb"
