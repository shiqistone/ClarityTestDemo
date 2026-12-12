"""命令行入口。

  python -m uploader login xiaohongshu              # 扫码登录并保存状态
  python -m uploader check posts.yaml               # 只校验清单，不开浏览器
  python -m uploader upload xiaohongshu posts.yaml  # 演练：填好但不发布
  python -m uploader upload xiaohongshu posts.yaml --publish   # 真的发布

多平台分发（见 README「多平台分发」）：
  python -m uploader dist plan                      # 读 YouTube 记录，新视频排进 RedNote，打印排期
  python -m uploader dist run                       # 演练：把近 14 天要发的填进 RedNote，不提交
  python -m uploader dist run --publish             # 真的交给 RedNote 定时发布
  python -m uploader dist status                    # 查 RedNote 审核状态，未通过的打印原因

TikTok（官方 API，传到草稿箱，见 README「TikTok」）：
  python -m uploader tiktok login                   # 授权一次
  python -m uploader tiktok upload tiktok.yaml      # 演练：列出会传哪些
  python -m uploader tiktok upload tiktok.yaml --send
  python -m uploader tiktok status
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import ConfigError, load_manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m uploader", description="视频上传自动化")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="打开浏览器手动登录，并保存登录状态")
    p_login.add_argument("platform")

    p_check = sub.add_parser("check", help="只校验发布清单")
    p_check.add_argument("manifest", type=Path)

    p_up = sub.add_parser("upload", help="按清单上传")
    p_up.add_argument("platform")
    p_up.add_argument("manifest", type=Path)
    p_up.add_argument("--publish", action="store_true", help="真的点发布（默认只填写不发布）")
    p_up.add_argument("--headless", action="store_true", help="不显示浏览器窗口")
    p_up.add_argument("--slow", type=int, default=0, help="每步操作放慢的毫秒数，调试用")

    p_dist = sub.add_parser("dist", help="一个视频多平台分发")
    dsub = p_dist.add_subparsers(dest="dist_cmd", required=True)
    p_plan = dsub.add_parser("plan", help="扫描 YouTube 记录、加进队列、排期")
    p_show = dsub.add_parser("show", help="只看排期")
    p_run = dsub.add_parser("run", help="把近 14 天要发的交给平台定时发布")
    p_status = dsub.add_parser("status", help="查平台上每条笔记的审核状态，未通过的打印原因")
    for sp in (p_plan, p_show, p_run, p_status):
        sp.add_argument("--config", type=Path, default=Path("distribute.yaml"), help="分发配置，默认 distribute.yaml")
    p_run.add_argument("--platform", default="rednote")
    p_run.add_argument("--publish", action="store_true", help="真的提交（默认只填写不提交）")
    p_run.add_argument("--headless", action="store_true")
    p_run.add_argument("--slow", type=int, default=0)
    p_run.add_argument("--limit", type=int, default=14, help="一次最多处理几条")
    p_status.add_argument("--platform", default="rednote")
    p_status.add_argument("--headless", action="store_true")

    from .tiktok.cli import add_parser as add_tiktok
    add_tiktok(sub)

    args = ap.parse_args(argv)

    if args.cmd == "tiktok":
        from .tiktok.cli import main as tiktok_main
        return tiktok_main(args)

    if args.cmd == "dist":
        from .distribute.cli import main as dist_main
        return dist_main(args)

    if args.cmd in ("check", "upload"):
        try:
            manifest = load_manifest(args.manifest)
        except (ConfigError, OSError) as e:
            print(e, file=sys.stderr)
            return 2
        for w in manifest.warnings:
            print("提醒：" + w)
        print(f"清单通过校验，共 {len(manifest.posts)} 条")
        if args.cmd == "check":
            return 0

    from playwright.sync_api import sync_playwright

    from .platforms import PLATFORMS

    cls = PLATFORMS.get(args.platform)
    if cls is None:
        print(f"不支持的平台：{args.platform}，可选：{', '.join(PLATFORMS)}", file=sys.stderr)
        return 2

    with sync_playwright() as pw:
        if args.cmd == "login":
            cls(pw, headless=False).login()
            return 0
        up = cls(pw, headless=args.headless, timezone=manifest.timezone, slow_mo=args.slow)
        if args.publish:
            print("注意：--publish 已开启，会真的发布")
        up.upload(manifest.posts, publish=args.publish)
    return 0


if __name__ == "__main__":
    sys.exit(main())
