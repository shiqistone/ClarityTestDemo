"""TikTok 发布清单（tiktok.yaml）的读取和校验。离线可测。

和小红书清单分开，因为规则不同：TikTok 文案一段最多 2200 字，没有单独的标题框。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import yaml

from ..config import ConfigError, _normalize_topics, parse_time
from .api import MAX_VIDEO

CAPTION_MAX = 2200
VIDEO_EXTS = {".mp4", ".mov", ".webm"}


@dataclass
class TikTokPost:
    video: Path
    caption: str                     # 最终要贴进 TikTok 的整段文案（含 #话题）
    planned_at: Optional[datetime]   # 打算什么时候公开；API 不能定时，到时你在 App 里发或设定时
    key: str                         # 用来记“传过没有”，默认是视频文件名
    cover: Optional[Path] = None     # 网页填表时用的封面图（API 草稿用不到）

    def label(self) -> str:
        return f"{self.video.name}"


@dataclass
class TikTokManifest:
    posts: list[TikTokPost]
    timezone: str = "Europe/Vienna"
    warnings: list[str] = field(default_factory=list)


def build_caption(title: str, description: str, topics: list[str]) -> str:
    parts = [p for p in (title.strip(), description.strip()) if p]
    tags = " ".join("#" + t.replace(" ", "") for t in topics)
    if tags:
        parts.append(tags)
    return "\n\n".join(parts)


def caption_length(text: str) -> int:
    # 官方按 UTF-16 计数，emoji 算 2
    return len(text.encode("utf-16-le")) // 2


# TikTok Studio 网页定时：最早约 15 分钟后，最晚 10 天内
SCHEDULE_MIN = timedelta(minutes=15)
SCHEDULE_MAX = timedelta(days=10)


def schedule_problems(posts: list["TikTokPost"], now: datetime) -> list[str]:
    out = []
    for p in posts:
        if p.planned_at is None:
            continue
        d = p.planned_at - now
        if d < SCHEDULE_MIN:
            out.append(f"{p.key}：定时 {p.planned_at:%Y-%m-%d %H:%M} 距现在不到 15 分钟或已过去")
        elif d > SCHEDULE_MAX:
            out.append(f"{p.key}：定时 {p.planned_at:%Y-%m-%d %H:%M} 超过 10 天，TikTok 网页定不了，到时再填")
    return out


def load_tiktok_manifest(path: Path, check_files: bool = True) -> TikTokManifest:
    path = Path(path)
    data: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict) or not isinstance(data.get("posts"), list) or not data["posts"]:
        raise ConfigError("清单里需要有 posts: 列表，且至少一条")
    base = path.parent
    posts: list[TikTokPost] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()

    for i, item in enumerate(data["posts"], start=1):
        where = f"第 {i} 条"
        if not isinstance(item, dict):
            errors.append(f"{where}：格式不对，应该是键值对"); continue
        v = item.get("video")
        if not v:
            errors.append(f"{where}：缺少 video"); continue
        video = Path(str(v)).expanduser()
        video = video if video.is_absolute() else base / video
        if video.suffix.lower() not in VIDEO_EXTS:
            errors.append(f"{where}：TikTok 只收 mp4 / mov / webm：{video.name}")
        if check_files:
            if not video.is_file():
                errors.append(f"{where}：找不到视频文件 {video}")
            elif video.stat().st_size > MAX_VIDEO:
                errors.append(f"{where}：视频超过 4GB")

        title = str(item.get("title") or "").strip()
        desc = str(item.get("description") or "").strip()
        topics = _normalize_topics(item.get("topics"))
        caption = str(item["caption"]).strip() if item.get("caption") else build_caption(title, desc, topics)
        if not caption:
            warnings.append(f"{where}：没有文案，发布时只有视频")
        n = caption_length(caption)
        if n > CAPTION_MAX:
            errors.append(f"{where}：文案 {n} 字，超过 TikTok 上限 {CAPTION_MAX}")

        try:
            planned = parse_time(item.get("planned_at") or item.get("schedule_at"))
        except ValueError as e:
            errors.append(f"{where}：{e}"); planned = None

        cover = None
        if item.get("cover"):
            cover = Path(str(item["cover"])).expanduser()
            cover = cover if cover.is_absolute() else base / cover
            if cover.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                errors.append(f"{where}：cover 要是 jpg/png：{cover.name}")
            elif check_files and not cover.is_file():
                errors.append(f"{where}：找不到封面文件 {cover}")

        key = str(item.get("key") or video.name)
        if key in seen:
            errors.append(f"{where}：和前面重复了（{key}）")
        seen.add(key)
        posts.append(TikTokPost(video=video, caption=caption, planned_at=planned, key=key, cover=cover))

    if errors:
        raise ConfigError("清单有问题：\n  - " + "\n  - ".join(errors))
    return TikTokManifest(posts=posts, timezone=str(data.get("timezone") or "Europe/Vienna"), warnings=warnings)
