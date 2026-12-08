"""与平台无关的数据结构：一条待发布的视频。

小红书和以后的 TikTok 共用这个结构，平台差异放在各自的 platforms/ 模块里。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional


@dataclass
class VideoPost:
    video: Path
    title: str
    description: str = ""
    topics: list[str] = field(default_factory=list)
    cover: Optional[Path] = None
    # None 表示立即发布；否则为本地时间（见配置里的 timezone）
    schedule_at: Optional[datetime] = None

    def label(self) -> str:
        return f"{self.title}（{self.video.name}）"
