"""读取并校验发布清单（YAML）。

这里只做离线校验，不碰浏览器，所以可以单独测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import yaml

from .models import VideoPost

# 小红书标题上限 20 字（网页端输入框限制）
XHS_TITLE_MAX = 20
# 小红书正文上限 1000 字
XHS_DESC_MAX = 1000
# 假设：小红书定时发布可选范围是 1 小时后到 14 天内，以网页实际为准
XHS_SCHEDULE_MIN = timedelta(hours=1)
XHS_SCHEDULE_MAX = timedelta(days=14)

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".flv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

TIME_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S")


class ConfigError(ValueError):
    """清单里有问题，信息里会说明是第几条、哪个字段。"""


@dataclass
class Manifest:
    posts: list[VideoPost]
    timezone: str = "Asia/Shanghai"
    warnings: list[str] = field(default_factory=list)


def parse_time(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.replace(second=0, microsecond=0)
    text = str(value).strip()
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"时间格式不对：{text!r}，请写成 2026-12-20 20:00")


def _normalize_topics(raw: Any) -> list[str]:
    if raw in (None, ""):
        return []
    if isinstance(raw, str):
        raw = raw.replace("，", ",").split(",")
    topics = []
    for t in raw:
        t = str(t).strip().lstrip("#").strip()
        if t and t not in topics:
            topics.append(t)
    return topics


def load_manifest(path: Path, now: Optional[datetime] = None, check_files: bool = True) -> Manifest:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("posts"), list) or not data["posts"]:
        raise ConfigError("清单里需要有 posts: 列表，且至少一条")

    base = path.parent
    now = now or datetime.now()
    tz = str(data.get("timezone") or "Asia/Shanghai")
    posts: list[VideoPost] = []
    warnings: list[str] = []
    errors: list[str] = []

    for i, item in enumerate(data["posts"], start=1):
        where = f"第 {i} 条"
        if not isinstance(item, dict):
            errors.append(f"{where}：格式不对，应该是键值对")
            continue

        def resolve(key: str) -> Optional[Path]:
            v = item.get(key)
            if not v:
                return None
            p = Path(str(v)).expanduser()
            return p if p.is_absolute() else (base / p)

        video = resolve("video")
        title = str(item.get("title") or "").strip()
        desc = str(item.get("description") or "").strip()
        cover = resolve("cover")

        if video is None:
            errors.append(f"{where}：缺少 video")
        else:
            if video.suffix.lower() not in VIDEO_EXTS:
                errors.append(f"{where}：video 不像视频文件：{video.name}")
            if check_files and not video.is_file():
                errors.append(f"{where}：找不到视频文件 {video}")

        if not title:
            errors.append(f"{where}：缺少 title")
        elif len(title) > XHS_TITLE_MAX:
            errors.append(f"{where}：标题 {len(title)} 字，超过小红书上限 {XHS_TITLE_MAX} 字")

        if len(desc) > XHS_DESC_MAX:
            errors.append(f"{where}：正文 {len(desc)} 字，超过上限 {XHS_DESC_MAX} 字")

        if cover is not None:
            if cover.suffix.lower() not in IMAGE_EXTS:
                errors.append(f"{where}：cover 不像图片文件：{cover.name}")
            if check_files and not cover.is_file():
                errors.append(f"{where}：找不到封面文件 {cover}")

        try:
            schedule_at = parse_time(item.get("schedule_at"))
        except ValueError as e:
            errors.append(f"{where}：{e}")
            schedule_at = None
        if schedule_at is not None:
            delta = schedule_at - now
            if delta < XHS_SCHEDULE_MIN:
                errors.append(f"{where}：定时 {schedule_at:%Y-%m-%d %H:%M} 距现在不到 1 小时（或已过去）")
            elif delta > XHS_SCHEDULE_MAX:
                warnings.append(f"{where}：定时超过 14 天，小红书可能不允许")

        topics = _normalize_topics(item.get("topics"))
        if len(topics) > 10:
            warnings.append(f"{where}：话题有 {len(topics)} 个，建议不超过 10 个")

        if video is not None and title:
            posts.append(VideoPost(video=video, title=title, description=desc,
                                   topics=topics, cover=cover, schedule_at=schedule_at,
                                   ai_content=bool(item.get("ai_content")),
                                   collection=(str(item["collection"]).strip() if item.get("collection") else None)))

    if errors:
        raise ConfigError("清单有问题：\n  - " + "\n  - ".join(errors))
    return Manifest(posts=posts, timezone=tz, warnings=warnings)
