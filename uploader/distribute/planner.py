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
REPO_ROOT = Path(__file__).resolve().parents[2]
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
    # daily：每天一期（time 那个点），按 rotation 轮流。
    # sync：和 YouTube 同一时刻发；已经在 YouTube 公开过的旧视频，每天 time 补发一条，补完为止。
    mode: str = "daily"
    # 万物有歌的 Short 是给完整 MV 做宣传的：和 MV 同一天发，排在 MV 之后这么多分钟，不另占一天
    pair_offset: int = 10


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
    texts: dict[str, dict] = field(default_factory=dict)   # 平台名 -> {视频 key: {title, description}}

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
                                start=start, not_before_youtube=bool(s.get("not_before_youtube", True)),
                                mode=str(s.get("mode") or "daily"),
                                pair_offset=int(s.get("pair_offset", 10)))
        if schedules[p].mode not in ("daily", "sync"):
            raise DistError(f"{p} 的 mode 只能是 daily 或 sync")
    for s in series.values():
        for p in s.platforms:
            if p not in schedules:
                raise DistError(f"系列 {s.key} 要发 {p}，但 schedules 里没有 {p} 的排期")

    texts: dict[str, dict] = {}
    for t in (data.get("texts") or []):
        tp = Path(str(t))
        if not tp.is_absolute():
            tp = base / tp if (base / tp).is_file() else REPO_ROOT / tp   # 也认仓库根目录下的
        if not tp.is_file():
            raise DistError(f"找不到文案文件 {tp}")
        for plat, entries in (yaml.safe_load(tp.read_text(encoding="utf-8")) or {}).items():
            texts.setdefault(plat, {}).update(entries or {})

    q = Path(str(data.get("queue") or "dist_queue.yaml"))
    return DistConfig(path=path, timezone=tz, queue_path=q if q.is_absolute() else base / q,
                      series=series, schedules=schedules, texts=texts)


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
    t = re.sub(r"\s*#\S+", "", src.title)          # 去掉标题里的 #话题
    t = t.split("｜")[0].split("|")[0].strip()
    if len(t) <= XHS_TITLE_MAX:
        return t
    # 太长：试着只留第一句问句，如「七座桥每座只走一次，能走完吗？」
    for mark in ("？", "！"):
        i = t.find(mark)
        if 0 < i < XHS_TITLE_MAX:
            return t[:i + 1]
    movie = str(src.extra.get("movie") or "")
    if movie and len(movie) + 2 <= XHS_TITLE_MAX:
        return f"《{movie}》"
    return t  # 太长，标记为待改


def draft_description(src: SourceVideo, collection: str = "") -> str:
    d = src.description
    for cut in ("⏱", "📝", "{chapters}"):
        i = d.find(cut)
        if i > 0:
            d = d[:i]
    lines = []
    for line in d.splitlines():
        if "完整版" in line and src.extra.get("kind") == "short":
            where = f"，在合集「{collection}」里" if collection else ""
            lines.append(f"▶ 完整版 MV《{src.extra.get('movie', '')}》{where}")
            continue
        if "youtu" in line or re.fullmatch(r"(\s*#\S+)+\s*", line):
            continue                                     # 去掉 YouTube 链接和整行话题
        lines.append(line)
    d = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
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
            if src.extra.get("group"):
                item["group"] = src.extra["group"]
            if src.extra.get("after"):
                item["after"] = src.extra["after"]
            for p, pset in s.platforms.items():
                entry = {"at": None, "status": PLANNED, "title": draft_title(src),
                         "description": draft_description(src, str(pset.get("collection") or "")),
                         "topics": list(pset.get("topics") or [])}
                entry.update(cfg.texts.get(p, {}).get(src.key) or {})
                if text_problems(entry):
                    entry["status"] = NEEDS_EDIT
                item[p] = entry
            items[src.key] = item
            added.append(src.key)
        else:
            item["youtube"] = yt
            item["video"] = str(src.video)
            # 之前标成「待改文案」的，如果现在文案文件里有了，就补上
            for p in s.platforms:
                e = item.get(p)
                over = cfg.texts.get(p, {}).get(src.key)
                if e and over and e.get("status") == NEEDS_EDIT:
                    e.update(over)
                    if not text_problems(e):
                        e["status"] = PLANNED
    return added


# ---------------- 排期 ----------------

def assign_slots(cfg: DistConfig, items: dict[str, dict], platform: str, now: datetime,
                 horizon_days: int = 60) -> list[tuple[str, datetime]]:
    """给还没排日子的条目排日子。已经排好的不动。返回新排的 (key, 时间)。
    daily：一天一期，系列按 rotation 轮流；某个系列没货就用另一个补。
           万物有歌的 Short 跟它的 MV 同一天发（MV 之后 pair_offset 分钟），算在同一期里。
    sync：YouTube 还没公开的，排在和 YouTube 同一时刻；已经公开的旧视频按 daily 的规则每天补一条。"""
    sch = cfg.schedules[platform]
    sync_mode = sch.mode == "sync"
    taken: dict[date, str] = {}
    waiting: dict[str, list[str]] = {k: [] for k in sch.rotation}
    for key, it in items.items():
        e = it.get(platform)
        if not e or e.get("status") == SKIP or it.get("series") not in waiting:
            continue
        at = _parse(e.get("at"))
        if at:
            if not sync_mode or e.get("rule") == "daily":
                taken[at.date()] = it["series"]
        elif e.get("status") in (PLANNED, NEEDS_EDIT):
            waiting[it["series"]].append(key)

    def yt_at(k: str) -> datetime:
        return _parse(items[k]["youtube"].get("at")) or datetime.max

    def order(k: str):
        # 同一首歌的 MV 和 Short 排在一起，MV 在前
        g = items[k].get("group")
        base = yt_at(g) if g in items else yt_at(k)
        return (base, g or k, 1 if items[k].get("after") else 0)

    def mv_of(k: str) -> Optional[str]:
        """Short 对应的完整 MV（还在队列里、没跳过的）；不是 Short 或 MV 不发就返回 None。"""
        a = items[k].get("after")
        if not a or a not in items:
            return None
        e = items[a].get(platform) or {}
        return None if e.get("status") == SKIP else a

    def pair_time(mv_slot: datetime) -> datetime:
        return mv_slot + timedelta(minutes=sch.pair_offset)

    result = []
    if sync_mode:
        for series in waiting:
            for k in list(waiting[series]):
                y = yt_at(k)
                if y != datetime.max and y - now >= SCHEDULE_MIN:
                    items[k][platform]["at"] = _fmt(y)
                    items[k][platform]["rule"] = "sync"
                    waiting[series].remove(k)
                    result.append((k, y))

    for k in waiting:
        waiting[k].sort(key=order)

    def place_pair(mv: str, mv_slot: datetime, series: str) -> None:
        # 把这首歌的 Short 跟着 MV 排在同一天
        for k in [k for k in waiting[series] if items[k].get("after") == mv]:
            t = pair_time(mv_slot)
            if t - now < SCHEDULE_MIN or (sch.not_before_youtube and yt_at(k) > t):
                continue
            waiting[series].remove(k)
            items[k][platform]["at"] = _fmt(t)
            items[k][platform]["rule"] = "pair"
            result.append((k, t))

    # MV 以前已经排好、Short 是新来的：跟上 MV
    for series in waiting:
        for k in list(waiting[series]):
            mv = mv_of(k)
            mv_at = _parse((items[mv].get(platform) or {}).get("at")) if mv else None
            if mv_at:
                place_pair(mv, mv_at, series)

    day = max(sch.start or now.date(), now.date())
    for _ in range(horizon_days * (3 if sync_mode else 1)):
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
            # MV 还在等的 Short 不单独占一天，跟 MV 一起走
            cands = [k for k in waiting[series]
                     if (not sch.not_before_youtube or yt_at(k) <= slot) and mv_of(k) is None]
            if cands:
                k = cands[0]
                waiting[series].remove(k)
                items[k][platform]["at"] = _fmt(slot)
                items[k][platform]["rule"] = "daily"
                taken[day] = series
                result.append((k, slot))
                place_pair(k, slot, series)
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
