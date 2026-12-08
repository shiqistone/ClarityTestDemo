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


def cmd_status(cfg: DistConfig, platform: str, headless: bool) -> int:
    """读平台笔记管理，列出每条笔记的审核状态；未通过的打印原因。
    能按标题对上队列的，把 review 写进 dist_queue.yaml（rednote.review: 状态 / 原因 / 笔记 ID / 查看时间）。"""
    from playwright.sync_api import sync_playwright

    from ..platforms import PLATFORMS
    from ..platforms.xiaohongshu import fetch_notes

    cls = PLATFORMS.get(platform)
    if cls is None or not hasattr(cls, "note_manager_url"):
        print(f"还不支持查看 {platform} 的审核状态", file=sys.stderr)
        return 2
    with sync_playwright() as pw:
        notes = fetch_notes(cls(pw, headless=headless, timezone=cfg.timezone))
    items = load_queue(cfg.queue_path)
    by_title = {}
    for k, it in items.items():
        e = it.get(platform) or {}
        if e.get("title"):
            by_title.setdefault(e["title"], k)
    now = _now(cfg).strftime("%Y-%m-%d %H:%M")
    notes.sort(key=lambda n: n.get("schedule_ts") or n.get("visible_time") or 0)
    print(f"\n== {platform} 笔记审核状态（共 {len(notes)} 条）==")
    rejected = []
    for n in notes:
        ts = n.get("schedule_ts")
        when = (datetime.fromtimestamp(ts, cfg.tz).strftime("%Y-%m-%d %H:%M") + " 定时") if ts else (n.get("time", "") + " 北京")
        k = by_title.get(n["display_title"])
        print(f"  {n['review']:4}  {when:22}  {n['display_title']}" + ("" if k else "   （队列里没有）"))
        if n["review"] == "未通过":
            rejected.append(n)
            for line in (n.get("reason") or "（平台没写原因）").splitlines():
                print(f"          原因：{line}")
        if k:
            review = {"state": n["review"], "note_id": n["id"], "checked_at": now}
            if n.get("reason"):
                review["reason"] = n["reason"]
            items[k][platform]["review"] = review
    save_queue(cfg.queue_path, items)
    if rejected:
        print(f"\n有 {len(rejected)} 条未通过。在笔记管理里点「查看修改建议」→「修改笔记」改正文后重新提交，"
              f"定时和合集会保留；改好后把 {cfg.queue_path.name} 里对应的 description 也改掉。")
    print(f"\n审核状态已写进：{cfg.queue_path}")
    return 1 if rejected else 0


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
    if args.dist_cmd == "status":
        return cmd_status(cfg, args.platform, args.headless)
    return cmd_run(cfg, args.platform, args.publish, args.headless, args.slow, args.limit)
