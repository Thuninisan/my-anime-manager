"""按章节识别已有资源，预览和提交共用同一套批量选择规则。"""

import hashlib
import json
import logging
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from ... import config
from ...db.connection import new_session
from ...db.mapping_changes import blocked
from ...db.models import DownloadEpisode, Subscription, TorrentCard, WorkflowRecovery
from ...utils.torrent_file_reader import read_torrent_file_list
from ..media.library import prepare_library
from ..subscriptions.cleanup import identity

logger = logging.getLogger(__name__)


def coordinates(op):
    return (op.get("episode_mapping_snapshot") or {}).get("episode_mapping", {}).get("bangumi", {})


def episode_ids(op):
    return op.get("episode_ids") or [coordinates(op).get("episode_id")]


def inventory(session):
    """保留任务及文件粒度，避免用整季或整颗种子作为覆盖范围。"""
    active = dict(session.execute(select(Subscription.bangumi_id, Subscription.active)).all())
    for row in session.scalars(select(DownloadEpisode)):
        if row.status != "downloaded" and not row.download_path and not row.info_hash:
            continue
        yield dict(kind="RSS", sid=row.bangumi_id, sort=row.episode_number,
                   ids=[row.bangumi_episode_id] if row.bangumi_episode_id else [],
                   path=row.download_path, hash=row.info_hash.lower(), at=row.at,
                   protected=active.get(row.bangumi_id) != 0 or row.status != "downloaded")
    pending = set(session.scalars(select(WorkflowRecovery.business_key).where(
        WorkflowRecovery.workflow_type == "torrent_processing")))
    for card in session.scalars(select(TorrentCard).where(TorrentCard.completion_snapshot_json.is_not(None))):
        for op in json.loads(card.completion_snapshot_json)["files"]:
            if op["action"] == "hardlink":
                yield dict(kind="Torrent", sid=coordinates(op).get("subject_id"), ids=episode_ids(op),
                           path=op["target_path"], hash=card.info_hash, signature=op.get("media_identity"),
                           protected=card.info_hash in pending or card.status != "completed")


def analyze(request, *, is_admin):
    files = request["files"]
    catalog = request["preview_snapshot"]["episode_catalog"]["bangumi"]
    prepare_library(files + request["uploaded_subtitles"], request["preview_snapshot"],
                    config.RSS_DOWNLOAD_PATH or config.QBITTORRENT_SAVE_PATH)
    videos = {}
    groups = {}
    by_sort = {}
    for item in files:
        if item["is_subtitle"]:
            continue
        sid = item["episode_mapping"]["bangumi"]["subject_id"]
        directory = catalog[str(sid)]
        if sid not in groups:
            groups[sid] = dict(name=directory.get("name") or str(sid), sources=[], added=0, overlap=0, protected=0)
            for ep in directory["episodes"]:
                if ep.get("episode_type") == 0:
                    by_sort[sid, ep.get("episode_absolute")] = ep["episode_id"]
        item["regular_sorts"] = [ep["episode_absolute"] for ep in directory["episodes"]
                                 if ep["episode_id"] in item["episode_ids"] and ep.get("episode_type") == 0
                                 and ep.get("episode_absolute")]
        for eid in item["episode_ids"]:
            if eid in videos:
                raise HTTPException(409, "所选视频重复映射到同一章节")
            videos[eid] = sid
    selected_videos = {tuple(f["episode_ids"]) for f in files if not f["is_subtitle"]}
    for f in files + request["uploaded_subtitles"]:
        if f["is_subtitle"] and tuple(f["episode_ids"]) not in selected_videos:
            raise HTTPException(422, "字幕必须关联本次选择的视频")
    old = []
    overlap = set()
    protected = set()
    reason = None
    with new_session() as session:
        owners = list(inventory(session))
        for job in session.scalars(select(WorkflowRecovery).where(
                WorkflowRecovery.workflow_type == "torrent_processing")):
            for op in job.checkpoint["processing"]["files"]:
                if op["action"] == "hardlink":
                    owners.append(dict(kind="Torrent", sid=coordinates(op).get("subject_id"),
                                       ids=episode_ids(op), path=op["target_path"], protected=True))
    for owner in owners:
        sid = owner["sid"]
        if sid not in groups:
            continue
        ids = set(owner["ids"] or [by_sort.get((sid, owner.get("sort")))])
        hits = {eid for eid in ids if videos.get(eid) == sid}
        if not hits:
            continue
        if owner["kind"] == "Torrent" and not owner["protected"] and not Path(owner["path"]).is_file():
            continue
        group = groups[sid]
        if owner["kind"] not in group["sources"]:
            group["sources"].append(owner["kind"])
        if hits & overlap and not owner["protected"]:
            reason = "同一章节存在多个旧资源，请先核对入库记录"
        overlap.update(hits)
        if owner["protected"]:
            protected.update(hits)
            continue
        if hits != ids:
            reason = "旧视频包含未选中的章节，无法拆分替换"
        if not owner["hash"] or not owner["path"]:
            reason = "已有记录缺少种子哈希或媒体路径，无法安全替换"
        elif not (sig := identity(owner["path"])) or owner.get("signature", sig) not in (None, sig):
            reason = "旧媒体缺失或文件身份已变化，请核对入库记录"
        else:
            old.append(dict(owner, media=sig))
    if any(set(o["ids"] or [by_sort.get((o["sid"], o.get("sort")))]) & protected for o in old):
        reason = "已有章节正在处理，请等待完成后再覆盖"
    for eid, sid in videos.items():
        groups[sid]["protected" if eid in protected else "overlap" if eid in overlap else "added"] += 1
    if not overlap:
        return None, {}
    if any(blocked(sid) for sid in {o["sid"] for o in old if o["kind"] == "RSS"}):
        reason = "订阅正在变更映射或清理文件，请稍后重试"
    if not is_admin:
        reason = "仅管理员可覆盖已有资源"
    elif not old and not reason:
        reason = "连载中或处理中的资源受保护，不能覆盖"
    try:
        sizes = {f["name"]: f["size"] for f in read_torrent_file_list(request["torrent_path"])}
    except (OSError, ValueError, IndexError, TypeError) as exc:
        logger.exception("分析章节冲突时读取种子大小失败：%s", request.get("preview_id"))
        raise HTTPException(400, "无法读取种子文件清单") from exc
    modes = {}
    selected = {}
    for mode, skipped in (("replace", protected), ("fill", overlap)):
        allowed = videos.keys() - skipped
        error = reason if mode == "replace" else None
        keep = []
        for f in files:
            ids = set(f["episode_ids"])
            if ids & allowed and not ids <= allowed:
                error = "合并文件包含需要跳过的章节，无法拆分下载"
            if ids <= allowed:
                keep.append(f)
        if not allowed and not error:
            error = "没有可补充的章节"
        selected[mode] = keep
        modes[mode] = dict(count=len(allowed), size=sum(sizes.get(p, 0) for p in {f["torrent_path"] for f in keep}),
                           error=error, replaced=len(allowed & overlap))
    options = dict(groups=list(groups.values()), **modes)
    payload = json.dumps([request.get("preview_id"), [(f["torrent_path"], f["episode_ids"]) for f in files],
                          options["groups"], sorted(overlap), sorted(protected), sorted(old, key=lambda o: o["path"])],
                         ensure_ascii=False, sort_keys=True)
    options["revision"] = hashlib.sha256(payload.encode()).hexdigest()
    return options, dict(selected=selected, old=old)


def select_files(request):
    mode = request.get("strategy")
    options, plan = analyze(request, is_admin=mode == "replace")
    if not options and not mode:
        return []
    if not options or not mode or options["revision"] != request.get("conflict_revision"):
        raise HTTPException(409, "已有资源发生变化，请重新确认下载策略")
    if reason := options[mode]["error"]:
        raise HTTPException(409, reason)
    request["files"] = plan["selected"][mode]
    selected = {tuple(f["episode_ids"]) for f in request["files"] if not f["is_subtitle"]}
    request["uploaded_subtitles"] = [s for s in request["uploaded_subtitles"] if tuple(s["episode_ids"]) in selected]
    if mode != "replace":
        return []
    return plan["old"]
