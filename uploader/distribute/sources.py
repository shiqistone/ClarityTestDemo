"""从各系列已有的 YouTube 上传记录里找出视频。只读，不改那些项目里的任何文件。

每个系列一个读取函数，返回 SourceVideo 列表。时间统一换算到分发配置的时区，去掉时区信息。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo


@dataclass
class SourceVideo:
    key: str                      # 全局唯一，如 wanwu/17_鸡兔同笼、onenumbersky/A1
    series: str
    video: Path
    youtube_id: str
    youtube_at: Optional[datetime]  # YouTube 公开（或定时公开）的时间，分发时区
    title: str                    # YouTube 上的标题
    description: str = ""
    cover: Optional[Path] = None
    extra: dict = field(default_factory=dict)


def _to_tz(dt: datetime, src_tz: ZoneInfo, dst_tz: ZoneInfo) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=src_tz)
    return dt.astimezone(dst_tz).replace(tzinfo=None, second=0, microsecond=0)


def _parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.strip().replace("Z", "+00:00"))


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


# ---------------- 万物有歌：数学rap/发布/NN_歌名/publish/ ----------------

def scan_wanwu(root: Path, tz: ZoneInfo) -> list[SourceVideo]:
    """root 是「发布」目录。已上传到 YouTube（有 youtube_result.json 且有 video_id）的才算。
    同级的「发布_Shorts」里同名文件夹是这首歌的 Short，一起读出来，并和完整 MV 关联。"""
    root = Path(root)
    return _scan_wanwu_dir(root, root, tz, short=False) + _scan_wanwu_dir(root.parent / "发布_Shorts", root, tz, short=True)


def _scan_wanwu_dir(root: Path, main_root: Path, tz: ZoneInfo, short: bool) -> list[SourceVideo]:
    if not root.is_dir():
        return []
    defaults = main_root / "publish_defaults.json"
    src_tz = ZoneInfo(_load(defaults).get("timezone", "Asia/Shanghai")) if defaults.is_file() else ZoneInfo("Asia/Shanghai")
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and re.match(r"^\d+_", p.name)):
        res_p, meta_p = d / "publish" / "youtube_result.json", d / "publish" / "youtube.json"
        if not (res_p.is_file() and meta_p.is_file()):
            continue
        res, meta = _load(res_p), _load(meta_p)
        if not res.get("video_id"):
            continue
        when = (res.get("scheduled_at") or res.get("scheduled")
                or (res.get("release_approval") or {}).get("at") or res.get("uploaded_at"))
        at = None
        if when:
            try:
                at = _to_tz(_parse_iso(when), src_tz, tz)
            except ValueError:
                at = None
        video = Path(meta.get("video_file") or "")
        if not video.name:
            mp4s = sorted(d.glob("*.mp4"))
            video = mp4s[0] if mp4s else d / "missing.mp4"
        cover = Path(meta["thumbnail_file"]) if meta.get("thumbnail_file") else None
        mv_key = f"wanwu/{d.name}"
        out.append(SourceVideo(
            key=mv_key + ("/short" if short else ""), series="wanwu", video=video, youtube_id=res["video_id"],
            youtube_at=at, title=str(meta.get("title") or meta.get("movie") or d.name),
            description=str(meta.get("description") or ""), cover=cover,
            extra={"movie": d.name.split("_", 1)[-1], "kind": "short" if short else "mv",
                   "group": mv_key, "after": mv_key if short else None},
        ))
    return out


# ---------------- One Number Sky：Remotion/src/onenumbersky/publish*.json ----------------

def scan_onenumbersky(root: Path, tz: ZoneInfo) -> list[SourceVideo]:
    """root 是 Remotion 项目根目录。publish-log.json 里有 videoId 的才算已上传。"""
    root = Path(root)
    d = root / "src" / "onenumbersky"
    log_p, plan_p = d / "publish-log.json", d / "publish.json"
    if not log_p.is_file():
        return []
    log = _load(log_p)
    plan = {v["id"]: v for v in (_load(plan_p).get("videos", []) if plan_p.is_file() else [])}
    utc = ZoneInfo("UTC")
    out = []
    for vid, rec in log.items():
        if not rec.get("videoId"):
            continue
        st = rec.get("status") or {}
        at = None
        cand = st.get("publishAt")
        if not cand:
            m = re.search(r"(\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})?)", str(rec.get("requested") or ""))
            cand = m.group(1) if m else rec.get("uploadedAt")
        if cand:
            try:
                at = _to_tz(_parse_iso(cand), utc, tz)
            except ValueError:
                at = None
        p = plan.get(vid, {})
        file = p.get("file") or rec.get("file") or ""
        cover = (rec.get("thumbnail") or {}).get("file")
        out.append(SourceVideo(
            key=f"onenumbersky/{vid}", series="onenumbersky", video=root / file if file else root / f"{vid}.mp4",
            youtube_id=rec["videoId"], youtube_at=at, title=str(rec.get("title") or p.get("title") or vid),
            description=str(p.get("note") or ""), cover=(root / cover) if cover else None,
            extra={"id": vid},
        ))
    out.sort(key=lambda v: (v.youtube_at or datetime.max))
    return out


SCANNERS: dict[str, Callable[[Path, ZoneInfo], list[SourceVideo]]] = {
    "wanwu": scan_wanwu,
    "onenumbersky": scan_onenumbersky,
}
