"""python -m uploader tiktok ...

  login [--paste]           在 TikTok 官方页面授权（一次，之后自动续期一年）
  check tiktok.yaml         只校验清单
  upload tiktok.yaml        演练：列出这次会传哪几条，不上传
  upload tiktok.yaml --send 真的传进你的 TikTok 草稿箱（收件箱）
  status                    查已传视频的处理状态

网页方式（不进草稿箱，填好后你自己点定时发布）：
  web-login                 打开浏览器，你自己登录 TikTok 一次
  web tiktok.yaml           逐条在 TikTok Studio 填好视频、文案、封面、定时，停住等你点
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from ..config import ConfigError
from . import auth
from .api import DONE_STATUSES, Client, TikTokError, plan_chunks
from .manifest import TikTokPost, load_tiktok_manifest

ROOT = Path(__file__).resolve().parents[2]
RECORD_FILE = ROOT / "tiktok_uploads.json"     # 传过哪些（.gitignore）
CAPTIONS_FILE = ROOT / "tiktok_captions.md"   # 要贴进 App 的文案清单（.gitignore）

# 官方限制：24 小时内最多 5 条待处理的草稿
DAILY_PENDING_MAX = 5


def add_parser(sub) -> None:
    p = sub.add_parser("tiktok", help="TikTok：用官方 API 传到草稿箱")
    s = p.add_subparsers(dest="tt_cmd", required=True)
    lg = s.add_parser("login", help="在 TikTok 官方页面授权")
    lg.add_argument("--paste", action="store_true",
                    help="备用方式：回调到 GitHub Pages 页面，再把页面上的网址粘贴回来")
    c = s.add_parser("check", help="只校验清单"); c.add_argument("manifest", type=Path)
    u = s.add_parser("upload", help="传到草稿箱（默认演练）")
    u.add_argument("manifest", type=Path)
    u.add_argument("--send", action="store_true", help="真的上传（默认只列出不上传）")
    u.add_argument("--limit", type=int, default=DAILY_PENDING_MAX, help="这次最多传几条")
    s.add_parser("status", help="查已传视频的处理状态")
    s.add_parser("web-login", help="网页方式：打开浏览器，你自己登录 TikTok 一次")
    w = s.add_parser("web", help="网页方式：在 TikTok Studio 填好视频/文案/封面/定时，停住等你点发布")
    w.add_argument("manifest", type=Path)
    w.add_argument("--only", nargs="*", help="只处理这些 key")


# ---------- 记录 ----------
def load_records(path: Path = RECORD_FILE) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def save_records(recs: list[dict], path: Path = RECORD_FILE) -> None:
    path.write_text(json.dumps(recs, ensure_ascii=False, indent=2), encoding="utf-8")


def quota_left(recs: list[dict], now: datetime) -> int:
    since = now - timedelta(hours=24)
    used = sum(1 for r in recs if datetime.fromisoformat(r["sent_at"]) > since)
    return max(0, DAILY_PENDING_MAX - used)


def pick(posts: list[TikTokPost], recs: list[dict], limit: int) -> list[TikTokPost]:
    done = {r["key"] for r in recs if r.get("status") != "FAILED"}
    todo = [p for p in posts if p.key not in done]
    todo.sort(key=lambda p: (p.planned_at is None, p.planned_at or datetime.max))
    return todo[:max(0, limit)]


def write_captions(recs: list[dict], path: Path = CAPTIONS_FILE) -> None:
    lines = ["# TikTok 待发布文案", "",
             "视频已在 TikTok App 的收件箱 / 草稿里。逐条打开，贴上文案，按计划时间发布或在 App 里设定时。", ""]
    for r in recs:
        if r.get("published_by_you"):
            continue
        when = r.get("planned_at") or "尽快"
        lines += [f"## {r['key']}（计划 {when}，状态 {r.get('status', '?')}）", "", "```", r["caption"], "```", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


# ---------- 命令 ----------
def main(args) -> int:
    try:
        return _main(args)
    except (ConfigError, auth.AuthError, TikTokError, OSError, yaml.YAMLError) as e:
        print(e, file=sys.stderr)
        return 2


def _main(args) -> int:
    if args.tt_cmd == "web-login":
        from . import web
        web.login()
        return 0

    if args.tt_cmd == "web":
        from . import web
        from .manifest import schedule_problems
        m = load_tiktok_manifest(args.manifest)
        posts = [p for p in m.posts if not args.only or p.key in args.only]
        bad = schedule_problems(posts, datetime.now())
        if bad:
            print("这些条目的定时有问题，先跳过：\n  - " + "\n  - ".join(bad))
            bad_keys = {b.split("：")[0] for b in bad}
            posts = [p for p in posts if p.key not in bad_keys]
        web.run(posts, m.timezone)
        return 0

    if args.tt_cmd == "check":
        m = load_tiktok_manifest(args.manifest)
        for w in m.warnings:
            print("提醒：" + w)
        print(f"清单通过校验，共 {len(m.posts)} 条")
        return 0

    def make_client() -> Client:
        return Client(*auth.load_app())

    if args.tt_cmd == "login":
        client = make_client()
        tok = auth.login_paste(client) if args.paste else auth.login(client)
        print(f"授权成功，权限：{tok.get('scope')}。token 存在 {auth.TOKEN_FILE}，一年内自动续期。")
        return 0

    recs = load_records()

    if args.tt_cmd == "status":
        if not recs:
            print("还没有传过视频"); return 0
        client = make_client()
        token = auth.access_token(client)
        for r in recs:
            if r.get("status") not in DONE_STATUSES:
                d = client.status(token, r["publish_id"])
                r["status"] = d.get("status", r.get("status"))
                if d.get("fail_reason"):
                    r["fail_reason"] = d["fail_reason"]
            reason = f"，原因 {r['fail_reason']}" if r.get("fail_reason") else ""
            print(f"{r['key']}: {r.get('status')}{reason}")
        save_records(recs)
        write_captions(recs)
        return 0

    # upload
    m = load_tiktok_manifest(args.manifest)
    for w in m.warnings:
        print("提醒：" + w)
    now = datetime.now()
    left = quota_left(recs, now)
    batch = pick(m.posts, recs, min(args.limit, left))
    if not batch:
        print("没有要传的：都传过了，或者 24 小时内已传满 5 条（TikTok 官方限制）")
        return 0
    print(f"这次会传 {len(batch)} 条（24 小时内还能传 {left} 条）：")
    for p in batch:
        print(f"  - {p.label()}  计划 {p.planned_at:%Y-%m-%d %H:%M}" if p.planned_at else f"  - {p.label()}  计划 尽快")
    if not args.send:
        print("这是演练，没有上传。确认无误后加 --send 再运行一次。")
        return 0

    client = make_client()
    token = auth.access_token(client)
    for p in batch:
        plan = plan_chunks(p.video.stat().st_size)
        print(f"上传 {p.label()}（{plan.video_size / 1024 / 1024:.1f} MB，{plan.total_chunk_count} 片）…")
        init = client.inbox_init(token, plan)
        client.put_chunks(init["upload_url"], p.video, plan,
                          progress=lambda i, n: print(f"    {i}/{n}"))
        rec = {"key": p.key, "video": str(p.video), "publish_id": init["publish_id"],
               "caption": p.caption, "planned_at": p.planned_at.strftime("%Y-%m-%d %H:%M") if p.planned_at else None,
               "sent_at": datetime.now().isoformat(timespec="seconds"), "status": "PROCESSING_UPLOAD"}
        # 等 TikTok 处理完（通常一两分钟），超时也不要紧，之后用 status 查
        for _ in range(20):
            time.sleep(6)
            d = client.status(token, rec["publish_id"])
            rec["status"] = d.get("status", rec["status"])
            if d.get("fail_reason"):
                rec["fail_reason"] = d["fail_reason"]
            if rec["status"] in DONE_STATUSES:
                break
        recs.append(rec)
        save_records(recs)  # 每条传完就记，断了也不会重复传
        print(f"  状态：{rec['status']}" + (f"，原因 {rec['fail_reason']}" if rec.get("fail_reason") else ""))
    write_captions(recs)
    print(f"完成。去 TikTok App 收件箱里点开通知继续发布，文案在 {CAPTIONS_FILE}")
    return 0
