"""分发配置、队列和排期。全部离线，不开浏览器，可以单独测试。

队列文件（默认 dist_queue.yaml）是给人看、也可以手改的：
- 改 title / description / topics，下次发布就用改过的。
- 把 status 改成 skip，这一条就不发，也不占日子。
- at 是排好的时间；删掉 at，下次 plan 会重新给它找一天。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import yaml

from ..config import XHS_DESC_MAX, XHS_TITLE_MAX
from .sources import SCANNERS, SourceVideo

FMT = "%Y-%m-%d %H:%M"
# 平台定时发布允许的范围（RedNote 同小红书，假设 1 小时后到 14 天内）
SCHEDULE_MIN = timedelta(hours=1)
SCHEDULE_MAX = timedelta(days=14)

PLANNED, DONE, SKIP, NEEDS_EDIT = "planned", "done", "skip", "needs_edit"


class DistError(ValueError):
    pass


# ---------------- 配置 ----------------

@dataclass
class Schedule:
    platform: str
    time: time
    rotation: list[str]
    start: Optional[date] = None
    not_before_youtube: bool = True


@dataclass
class Series:
    key: str
    name: str
    source: Path
    platforms: dict[str, dict]       # 平台名 -> 该系列在该平台的设置（合集、话题……）


@dataclass
class DistConfig:
    path: Path
    timezone: str
    queue_path: Path
    series: dict[str, Series]
    schedules: dict[str, Schedule]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def _parse_hhmm(v: Any) -> time:
    if isinstance(v, int):           # YAML 会把 13:00 读成 780（分钟）
        return time(v // 60, v % 60)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(v).strip())
    if not m:
        raise DistError(f"时间要写成 13:00 这样，现在是 {v!r}")
    return time(int(m.group(1)), int(m.group(2)))


def load_config(path: Path) -> DistConfig:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    base = path.parent
    tz = str(data.get("timezone") or "Europe/Berlin")
    try:
        ZoneInfo(tz)
    except Exception:
        raise DistError(f"不认识的时区：{tz}")

    series: dict[str, Series] = {}
    for key, s in (data.get("series") or {}).items():
        if key not in SCANNERS:
            raise DistError(f"系列 {key} 没有对应的读取方式，可选：{', '.join(SCANNERS)}")
        src = Path(str(s.get("source") or ""))
        series[key] = Series(key=key, name=str(s.get("name") or key),
                             source=src if src.is_absolute() else base / src,
                             platforms={p: (v or {}) for p, v in (s.get("platforms") or {}).items()})
    if not series:
        raise DistError("配置里需要 series:，至少一个系列")

    schedules: dict[str, Schedule] = {}
    for p, s in (data.get("schedules") or {}).items():
        rot = list(s.get("rotation") or series.keys())
        for r in rot:
            if r not in series:
                raise DistError(f"{p} 的 rotation 里有不存在的系列：{r}")
        start = s.get("start")
        if isinstance(start, str):
            start = date.fromisoformat(start)
        schedules[p] = Schedule(platform=p, time=_parse_hhmm(s.get("time", "13:00")), rotation=rot,
                                start=start, not_before_youtube=bool(s.get("not_before_youtube", True)))
    for s in series.values():
        for p in s.platforms:
            if p not in schedules:
                raise DistError(f"系列 {s.key} 要发 {p}，但 schedules 里没有 {p} 的排期")

    q = Path(str(data.get("queue") or "dist_queue.yaml"))
    return DistConfig(path=path, timezone=tz, queue_path=q if q.is_absolute() else base / q,
                      series=series, schedules=schedules)


# ---------------- 队列 ----------------

def load_queue(path: Path) -> dict[str, dict]:
    if not Path(path).is_file():
        return {}
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return data.get("items") or {}


def save_queue(path: Path, items: dict[str, dict]) -> None:
    head = ("# 分发队列：由 python -m uploader dist 维护，也可以手改。\n"
            "# 改标题/正文/话题直接改；不想发某条把 status 改成 skip；删掉 at 会重新排。\n")
    body = yaml.safe_dump({"items": items}, allow_unicode=True, sort_keys=False, width=1000)
    Path(path).write_text(head + body, encoding="utf-8")


def _fmt(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime(FMT) if dt else None


def _parse(v: Any) -> Optional[datetime]:
    if not v:
        return None
    if isinstance(v, datetime):
        return v
    return datetime.strptime(str(v), FMT)


# ---------------- 文案草稿 ----------------

def draft_title(src: SourceVideo) -> str:
    t = src.title.split("｜")[0].split("|")[0].strip()
    if len(t) <= XHS_TITLE_MAX:
        return t
    movie = str(src.extra.get("movie") or "")
    if movie and len(movie) + 2 <= XHS_TITLE_MAX:
        return f"《{movie}》"
    return t  # 太长，标记为待改


def draft_description(src: SourceVideo) -> str:
    d = src.description
    for cut in ("⏱", "📝", "{chapters}"):
        i = d.find(cut)
        if i > 0:
            d = d[:i]
    d = re.sub(r"\n{3,}", "\n\n", d).strip()
    return d[:XHS_DESC_MAX]


def text_problems(entry: dict) -> list[str]:
    errs = []
    t = str(entry.get("title") or "")
    if not t:
        errs.append("没有标题")
    elif len(t) > XHS_TITLE_MAX:
        errs.append(f"标题 {len(t)} 字，超过 {XHS_TITLE_MAX} 字，请在队列里改短")
    if len(str(entry.get("description") or "")) > XHS_DESC_MAX:
        errs.append(f"正文超过 {XHS_DESC_MAX} 字")
    return errs


# ---------------- 同步：把新视频加进队列 ----------------

def sync(cfg: DistConfig, items: dict[str, dict], found: list[SourceVideo]) -> list[str]:
    """把 YouTube 上新出现的视频加进队列，返回新加的 key。已有的条目只更新 YouTube 信息，不动人改过的文案。"""
    added = []
    for src in found:
        s = cfg.series[src.series]
        item = items.get(src.key)
        yt = {"id": src.youtube_id, "at": _fmt(src.youtube_at)}
        if item is None:
            item = {"series": src.series, "video": str(src.video),
                    "cover": str(src.cover) if src.cover else None, "youtube": yt}
            for p, pset in s.platforms.items():
                entry = {"at": None, "status": PLANNED, "title": draft_title(src),
                         "description": draft_description(src),
                         "topics": list(pset.get("topics") or [])}
                if text_problems(entry):
                    entry["status"] = NEEDS_EDIT
                item[p] = entry
            items[src.key] = item
            added.append(src.key)
        else:
            item["youtube"] = yt
            item["video"] = str(src.video)
    return added


# ---------------- 排期 ----------------

def assign_slots(cfg: DistConfig, items: dict[str, dict], platform: str, now: datetime,
                 horizon_days: int = 60) -> list[tuple[str, datetime]]:
    """给还没排日子的条目排日子：一天一期，系列按 rotation 轮流；某个系列没货就用另一个补。
    已经排好的不动。返回新排的 (key, 时间)。"""
    sch = cfg.schedules[platform]
    taken: dict[date, str] = {}
    waiting: dict[str, list[str]] = {k: [] for k in sch.rotation}
    for key, it in items.items():
        e = it.get(platform)
        if not e or e.get("status") == SKIP or it.get("series") not in waiting:
            continue
        at = _parse(e.get("at"))
        if at:
            taken[at.date()] = it["series"]
        elif e.get("status") in (PLANNED, NEEDS_EDIT):
            waiting[it["series"]].append(key)

    def yt_at(k: str) -> datetime:
        return _parse(items[k]["youtube"].get("at")) or datetime.max

    for k in waiting:
        waiting[k].sort(key=yt_at)

    day = max(sch.start or now.date(), now.date())
    result = []
    for _ in range(horizon_days):
        if not any(waiting.values()):
            break
        slot = datetime.combine(day, sch.time)
        if day in taken or slot - now < SCHEDULE_MIN:
            day += timedelta(days=1)
            continue
        prev = [taken[d] for d in sorted(taken) if d < day]
        last = prev[-1] if prev else None
        order = list(sch.rotation)
        if last in order:
            i = order.index(last)
            order = order[i + 1:] + order[:i + 1]
        for series in order:
            cands = [k for k in waiting[series] if not sch.not_before_youtube or yt_at(k) <= slot]
            if cands:
                k = cands[0]
                waiting[series].remove(k)
                items[k][platform]["at"] = _fmt(slot)
                taken[day] = series
                result.append((k, slot))
                break
        day += timedelta(days=1)
    return result


def due(cfg: DistConfig, items: dict[str, dict], platform: str, now: datetime) -> list[str]:
    """现在可以交给平台定时发布的条目：已排日子、状态 planned、在 1 小时后到 14 天内。"""
    out = []
    for key, it in items.items():
        e = it.get(platform)
        if not e or e.get("status") != PLANNED:
            continue
        at = _parse(e.get("at"))
        if at and SCHEDULE_MIN <= at - now <= SCHEDULE_MAX:
            out.append(key)
    out.sort(key=lambda k: items[k][platform]["at"])
    return out


def overview(cfg: DistConfig, items: dict[str, dict], platform: str) -> list[dict]:
    rows = []
    for key, it in items.items():
        e = it.get(platform)
        if not e:
            continue
        rows.append({"key": key, "series": cfg.series[it["series"]].name if it["series"] in cfg.series else it["series"],
                     "at": e.get("at"), "status": e.get("status"), "title": e.get("title"),
                     "youtube_at": (it.get("youtube") or {}).get("at")})
    rows.sort(key=lambda r: (r["at"] is None, r["at"] or "", r["youtube_at"] or ""))
    return rows
