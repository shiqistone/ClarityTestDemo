"""python -m uploader dist ... 的实现。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from ..models import VideoPost
from .planner import (DONE, NEEDS_EDIT, DistConfig, DistError, assign_slots, due, load_config,
                      load_queue, overview, save_queue, sync, text_problems)
from .sources import SCANNERS

STATUS_ZH = {"planned": "待发", "done": "已交给平台", "skip": "跳过", "needs_edit": "待改文案"}


def _now(cfg: DistConfig) -> datetime:
    return datetime.now(cfg.tz).replace(tzinfo=None, second=0, microsecond=0)


def print_table(cfg: DistConfig, items: dict, platform: str) -> None:
    rows = overview(cfg, items, platform)
    print(f"\n== {platform} 排期（{cfg.timezone}）==")
    if not rows:
        print("  （空）")
    for r in rows:
        print(f"  {r['at'] or '未排':16}  {STATUS_ZH.get(r['status'], r['status']):6}  "
              f"{r['series']:14}  {r['title']}   [YouTube {r['youtube_at'] or '?'}]")


def cmd_plan(cfg: DistConfig) -> int:
    items = load_queue(cfg.queue_path)
    found = []
    for s in cfg.series.values():
        if not s.source.exists():
            print(f"提醒：找不到 {s.name} 的目录 {s.source}，这次跳过")
            continue
        vids = SCANNERS[s.key](s.source, cfg.tz)
        print(f"{s.name}：YouTube 上已有 {len(vids)} 支")
        found += vids
    added = sync(cfg, items, found)
    for k in added:
        print(f"  新加入队列：{k}")
    now = _now(cfg)
    for p in cfg.schedules:
        for k, at in assign_slots(cfg, items, p, now):
            print(f"  {p} 排到 {at:%Y-%m-%d %H:%M}：{k}")
    save_queue(cfg.queue_path, items)
    for p in cfg.schedules:
        print_table(cfg, items, p)
    bad = [k for k, it in items.items() for p in cfg.schedules if (it.get(p) or {}).get("status") == NEEDS_EDIT]
    if bad:
        print(f"\n有 {len(bad)} 条文案要改（多半是标题超过 20 字），改 {cfg.queue_path.name} 里的 title，"
              f"再把 status 改成 planned。")
    print(f"\n队列已保存：{cfg.queue_path}")
    return 0


def cmd_show(cfg: DistConfig) -> int:
    items = load_queue(cfg.queue_path)
    for p in cfg.schedules:
        print_table(cfg, items, p)
    return 0


def cmd_run(cfg: DistConfig, platform: str, publish: bool, headless: bool, slow: int, limit: int) -> int:
    from playwright.sync_api import sync_playwright

    from ..platforms import PLATFORMS

    if platform not in cfg.schedules:
        print(f"配置里没有 {platform} 的排期", file=sys.stderr)
        return 2
    cls = PLATFORMS.get(platform)
    if cls is None:
        print(f"还没有 {platform} 的上传器", file=sys.stderr)
        return 2
    items = load_queue(cfg.queue_path)
    keys = due(cfg, items, platform, _now(cfg))[:limit]
    posts, ready = [], []
    for k in keys:
        it, e = items[k], items[k][platform]
        probs = text_problems(e)
        if probs:
            print(f"跳过 {k}：{'；'.join(probs)}")
            continue
        sset = cfg.series[it["series"]].platforms.get(platform, {})
        posts.append(VideoPost(
            video=Path(it["video"]), title=e["title"], description=e.get("description") or "",
            topics=list(e.get("topics") or []),
            cover=Path(it["cover"]) if it.get("cover") and Path(it["cover"]).is_file() else None,
            schedule_at=datetime.strptime(e["at"], "%Y-%m-%d %H:%M"),
            ai_content=bool(sset.get("ai_content", False)), collection=sset.get("collection")))
        ready.append(k)
    missing = [str(p.video) for p in posts if not p.video.is_file()]
    if missing:
        print("找不到视频文件：\n  " + "\n  ".join(missing), file=sys.stderr)
        return 2
    if not posts:
        print("现在没有要交给平台定时的条目（只处理 1 小时后到 14 天内的）。")
        return 0
    print(f"要交给 {platform} 定时发布 {len(posts)} 条：")
    for k, p in zip(ready, posts):
        print(f"  {p.schedule_at:%Y-%m-%d %H:%M}  {p.collection or '-'}  {p.title}")
    if publish:
        print("注意：--publish 已开启，会真的提交定时发布")

    def on_done(i: int) -> None:
        items[ready[i]][platform]["status"] = DONE
        items[ready[i]][platform]["submitted_at"] = _now(cfg).strftime("%Y-%m-%d %H:%M")
        save_queue(cfg.queue_path, items)

    with sync_playwright() as pw:
        up = cls(pw, headless=headless, timezone=cfg.timezone, slow_mo=slow)
        up.upload(posts, publish=publish, on_done=on_done if publish else None)
    return 0


def main(args) -> int:
    try:
        cfg = load_config(args.config)
    except (DistError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    if args.dist_cmd == "plan":
        return cmd_plan(cfg)
    if args.dist_cmd == "show":
        return cmd_show(cfg)
    return cmd_run(cfg, args.platform, args.publish, args.headless, args.slow, args.limit)
