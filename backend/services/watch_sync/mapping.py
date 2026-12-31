"""按已完成下载的最终文件路径查找章节。"""

import hashlib
import json
from collections import defaultdict
from pathlib import PurePosixPath

from sqlalchemy import select

from ...db.models import DownloadEpisode, TorrentCard
from ...db.watch import Override, db


def translate(raw, rules):
    path = PurePosixPath(raw or "")
    if not path.is_absolute() or ".." in path.parts:
        return ""
    for src in sorted(rules, key=len, reverse=True):
        if path.is_relative_to(src):
            return str(PurePosixPath(rules[src]) / path.relative_to(src))
    return str(path)


class Catalog:
    def __init__(self):
        self.files = defaultdict(set)
        with db() as s:
            self.overrides = {r.path: r for r in s.scalars(select(Override))}
            for r in s.scalars(
                select(DownloadEpisode).where(
                    DownloadEpisode.status == "downloaded",
                    DownloadEpisode.mapping_initialized,
                )
            ):
                if r.download_path:
                    self.files[r.download_path].add(
                        (r.bangumi_id, r.bangumi_episode_id or 0)
                    )
            for raw in s.scalars(
                select(TorrentCard.completion_snapshot_json).where(
                    TorrentCard.status == "completed"
                )
            ):
                if not raw:
                    continue
                try:
                    files = json.loads(raw)["files"]
                except (ValueError, KeyError, TypeError):
                    continue
                for f in files:
                    if f.get("action") != "hardlink" or not f.get("target_path"):
                        continue
                    snapshot = f.get("episode_mapping_snapshot") or {}
                    bg = (snapshot.get("episode_mapping") or {}).get("bangumi") or {}
                    if bg.get("subject_id"):
                        self.files[f["target_path"]].add(
                            (bg["subject_id"], bg.get("episode_id") or 0)
                        )

    def resolve(self, path, movie):
        entries = sorted(self.files.get(path, ()))
        if not entries:
            return "", []
        fingerprint = hashlib.sha256(json.dumps(entries).encode()).hexdigest()
        override = self.overrides.get(path)
        if override:
            return (
                fingerprint,
                override.targets if override.fingerprint == fingerprint else [],
            )
        if len(entries) != 1 or (not entries[0][1] and not movie):
            return fingerprint, []
        return fingerprint, [list(entries[0])]
