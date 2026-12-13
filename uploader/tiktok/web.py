"""TikTok Studio 网页：把视频、文案、封面、定时都填好，停在最后，由你自己点「定时发布 / Schedule」。

脚本**从不**点最后的发布按钮。没有任何躲检测的处理：用你电脑上装的 Edge/Chrome，
登录由你本人在脚本打开的窗口里完成，登录状态存在本机 auth/tiktok-web-profile（不提交）。

页面结构会变，所有元素定位集中在 SEL 里，每项有几个候选（英文/德文/中文界面都考虑了）。
这些定位参考公开资料写成，尚未在真实账号上验证，第一次试跑时可能需要微调。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from .manifest import TikTokPost

ROOT = Path(__file__).resolve().parents[2]
PROFILE_DIR = ROOT / "auth" / "tiktok-web-profile"
LOG_DIR = ROOT / "logs"
DONE_FILE = ROOT / "tiktok_web_done.json"   # 你确认已定时的条目（.gitignore）

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload?from=upload"
LOGIN_URL = "https://www.tiktok.com/login"


def _t(*words: str) -> list[str]:
    """同一个按钮在不同语言界面里的文字。"""
    return [f"text={w}" for w in words]


SEL = {
    "file_input": ["input[type=file][accept*='video']", "input[type=file]"],
    # 视频开始上传后才会出现的东西：文案框或上传进度
    "upload_started": [".public-DraftEditor-content", "[data-e2e='upload_status_container']",
                       "div[contenteditable='true']"],
    "upload_done": ["[data-e2e='upload_status_container'] :text-matches('Uploaded|Hochgeladen|已上传', 'i')",
                    *_t("Uploaded", "Hochgeladen", "已上传")],
    "caption": [".public-DraftEditor-content[contenteditable='true']", "div[contenteditable='true']"],
    "cover_edit": [".cover-container", *_t("Edit cover", "Cover bearbeiten", "编辑封面")],
    "cover_upload_tab": _t("Upload cover", "Upload image", "Cover hochladen", "Bild hochladen", "上传封面"),
    "cover_file_input": ["[role=dialog] input[type=file][accept*='image']", "input[type=file][accept*='image']"],
    "cover_confirm": ["[role=dialog] button:has-text('Confirm')", "[role=dialog] button:has-text('Save')",
                      "[role=dialog] button:has-text('Bestätigen')", "[role=dialog] button:has-text('Speichern')",
                      "[role=dialog] button:has-text('确认')", "[role=dialog] button:has-text('保存')"],
    "schedule_radio": ["input[type=radio][value='schedule']", ":text-is('Schedule')", ":text-is('Planen')",
                       ":text-is('定时')", ":text-is('定时发布')"],
    "schedule_date": [".scheduled-picker input >> nth=1", "input[placeholder*='Date']", "input[placeholder*='Datum']"],
    "schedule_time": [".scheduled-picker input >> nth=0", "input[placeholder*='Time']", "input[placeholder*='Uhrzeit']"],
    "post_button": ["button[data-e2e='post_video_button']", "button:has-text('Schedule')",
                    "button:has-text('Planen')", "button:has-text('Post')"],
}


def find(page, key: str, timeout: int = 10_000, state: str = "visible"):
    from playwright.sync_api import TimeoutError as PWTimeout
    cands: Iterable[str] = SEL[key]
    per = max(timeout // max(len(SEL[key]), 1), 1500)
    last = None
    for css in cands:
        loc = page.locator(css).first
        try:
            loc.wait_for(state=state, timeout=per)
            return loc
        except PWTimeout as e:
            last = e
    raise PWTimeout(f"找不到元素 [{key}]，候选：{SEL[key]}") from last


def _click(loc, what: str = "") -> None:
    """点一下，最多等 5 秒。被别的东西挡住时 Playwright 默认会来回滚动重试 30 秒，
    看起来像卡死，所以这里限时，不行就直接派发点击事件。"""
    try:
        loc.click(timeout=5000)
    except Exception:
        if what:
            print(f"    {what} 被挡住，改用直接点击")
        loc.dispatch_event("click")


# ---------- 记录 ----------
def load_done(path: Path = DONE_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def mark_done(key: str, planned_at: Optional[datetime], path: Path = DONE_FILE) -> None:
    d = load_done(path)
    d[key] = {"scheduled_for": planned_at.strftime("%Y-%m-%d %H:%M") if planned_at else None,
              "confirmed_at": datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------- 浏览器 ----------
def _open(pw, timezone: str):
    """用你电脑上装的浏览器（默认 Edge，可用 TIKTOK_BROWSER=chrome 改），独立的资料目录。"""
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    channel = os.environ.get("TIKTOK_BROWSER", "msedge")
    return pw.chromium.launch_persistent_context(
        str(PROFILE_DIR), channel=channel, headless=False,
        timezone_id=timezone, viewport={"width": 1440, "height": 900})


def _ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        return ""


def login(timezone: str = "Europe/Vienna") -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx = _open(pw, timezone)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_URL)
        _ask("请在打开的浏览器里登录 TikTok（扫码或账号都行）。登录好、能看到首页后，回到这里按回车…")
        ctx.close()
    print(f"登录状态已保存在 {PROFILE_DIR}")


# ---------- 填表 ----------
def _snapshot(page, tag: str) -> Path:
    LOG_DIR.mkdir(exist_ok=True)
    p = LOG_DIR / f"tiktok-web-{datetime.now():%Y%m%d-%H%M%S}-{tag}.png"
    try:
        page.screenshot(path=str(p))
    except Exception:
        pass
    return p


def _fill_caption(page, caption: str) -> None:
    box = find(page, "caption")
    _click(box, "文案框")
    page.keyboard.press("Control+A")   # 默认会填上文件名，先清掉
    page.keyboard.press("Delete")
    # 一个字一个字地打（直接粘贴会让 TikTok 的编辑器吞掉空格）。
    # 话题 # 会弹出联想列表，后面跟一个空格它就收起，所以最后也补一个空格。
    for i, line in enumerate(caption.split("\n")):
        if i:
            page.keyboard.press("Shift+Enter")
        if line:
            page.keyboard.type(line, delay=25)
            if "#" in line:
                page.keyboard.type(" ", delay=25)
                page.wait_for_timeout(600)


def _image_inputs(page):
    out = []
    for frame in _frames(page):
        for inp in frame.locator("input[type=file]").all():
            accept = (inp.get_attribute("accept") or "").lower()
            if "image" in accept or ".jpg" in accept or ".png" in accept:
                out.append(inp)
    return out


def _set_cover(page, cover: Path) -> bool:
    """打开「编辑封面」后，直接把图片交给封面的文件框；只有找不到文件框时才点「上传封面」，
    而且点的时候接住文件选择框，不让 Windows 的选择文件窗口弹出来。"""
    try:
        _click(find(page, "cover_edit", timeout=8000), "编辑封面")
        page.wait_for_timeout(2000)
        done = False
        for inp in _image_inputs(page):
            try:
                inp.set_input_files(str(cover))
                done = True
                break
            except Exception:
                continue
        if not done:
            tab = find(page, "cover_upload_tab", timeout=6000)
            try:
                with page.expect_file_chooser(timeout=5000) as fc:
                    _click(tab, "上传封面")
                fc.value.set_files(str(cover))
                done = True
            except Exception:
                # 页签点开后才出现文件框
                page.wait_for_timeout(1000)
                for inp in _image_inputs(page):
                    inp.set_input_files(str(cover))
                    done = True
                    break
        if not done:
            raise RuntimeError("没找到封面的文件框")
        page.wait_for_timeout(3000)
        _click(find(page, "cover_confirm", timeout=8000), "封面确认")
        page.wait_for_timeout(1500)
        return True
    except Exception as e:
        print(f"  封面没能自动设置（{str(e).splitlines()[0]}），请在页面上手动选。")
        page.keyboard.press("Escape")
        return False


def _set_schedule(page, when: datetime) -> bool:
    try:
        radio = find(page, "schedule_radio", timeout=8000, state="attached")
        radio.scroll_into_view_if_needed(timeout=3000)
        _click(radio, "定时选项")
        page.wait_for_timeout(1500)
        if page.locator("input[type=radio][value='schedule']").count() and \
                not page.locator("input[type=radio][value='schedule']").first.is_checked():
            raise RuntimeError("点了 Schedule 但没选上")
        for key, value in (("schedule_date", when.strftime("%Y-%m-%d")), ("schedule_time", when.strftime("%H:%M"))):
            box = find(page, key, timeout=5000)
            _click(box, "日期/时间框")
            box.fill(value, timeout=5000)
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
        return True
    except Exception as e:
        print(f"  定时没能自动填（{str(e).splitlines()[0]}），请在页面上手动选 {when:%Y-%m-%d %H:%M}。")
        return False


def _frames(page):
    return [page.main_frame] + [f for f in page.frames if f is not page.main_frame]


def _video_inputs(page):
    """页面（含 iframe）里所有收视频的文件框。不收图片的那种（封面用的）排除掉。"""
    out = []
    for frame in _frames(page):
        for inp in frame.locator("input[type=file]").all():
            accept = (inp.get_attribute("accept") or "").lower()
            if not accept or "video" in accept or ".mp4" in accept or ".mov" in accept:
                out.append(inp)
    return out


def _choose_video(page, video: Path) -> None:
    """直接把文件交给页面上的视频文件框，不点任何按钮（点按钮会弹出 Windows 的选择文件窗口）。"""
    page.wait_for_timeout(2000)
    inputs = _video_inputs(page)
    print(f"    找到 {len(inputs)} 个视频文件框")
    for inp in inputs:
        try:
            inp.set_input_files(str(video))
        except Exception as e:
            print(f"    这个文件框不接受：{str(e).splitlines()[0]}")
            continue
        if _started(page):
            return
    # 备用：模拟把文件拖进上传区域
    print("    改用拖放方式…")
    if _drop_file(page, video) and _started(page):
        return
    shot = _snapshot(page, "no-upload")
    raise RuntimeError(f"文件交给页面后没开始上传（截图 {shot}）。页面可能改版，或者有弹窗挡住。")


def _drop_file(page, video: Path) -> bool:
    import base64
    data = base64.b64encode(video.read_bytes()).decode()
    mime = "video/mp4" if video.suffix.lower() == ".mp4" else "video/quicktime"
    return bool(page.evaluate("""([b64, name, mime]) => {
        const bin = atob(b64); const arr = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
        const file = new File([arr], name, {type: mime});
        const dt = new DataTransfer(); dt.items.add(file);
        const zone = document.querySelector("[class*='upload'] [class*='drag'], [class*='upload-card'], [class*='uploader'], input[type=file]")?.closest('div') || document.body;
        for (const t of ['dragenter', 'dragover', 'drop'])
            zone.dispatchEvent(new DragEvent(t, {bubbles: true, cancelable: true, dataTransfer: dt}));
        return true;
    }""", [data, video.name, mime]))


def _started(page, timeout_ms: int = 60_000) -> bool:
    try:
        for frame in _frames(page):
            for css in SEL["upload_started"]:
                if frame.locator(css).count():
                    return True
        find(page, "upload_started", timeout=timeout_ms, state="attached")
        return True
    except Exception:
        return False


def fill_one(page, post: TikTokPost) -> list[str]:
    """填好一条，返回需要你手动补的项目。"""
    todo = []
    page.goto(UPLOAD_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if "login" in page.url:
        raise RuntimeError("登录已失效，请先运行：python -m uploader tiktok web-login")
    print("  上传视频…")
    _choose_video(page, post.video)
    print("  等待上传完成…")
    find(page, "upload_done", timeout=15 * 60 * 1000)
    print("  填写文案…")
    try:
        _fill_caption(page, post.caption)
    except Exception as e:
        todo.append(f"文案（{str(e).splitlines()[0]}）")
    if post.cover:
        print("  设置封面…")
        if not _set_cover(page, post.cover):
            todo.append("封面")
    if post.planned_at:
        print(f"  设置定时 {post.planned_at:%Y-%m-%d %H:%M}…")
        if not _set_schedule(page, post.planned_at):
            todo.append(f"定时 {post.planned_at:%Y-%m-%d %H:%M}")
    _snapshot(page, post.key)
    return todo


LOCK_FILE = ROOT / "auth" / "tiktok-web.lock"


def _alive(pid: int) -> bool:
    """进程是否还在。Windows 上不能用 os.kill(pid, 0)，那会直接结束进程。"""
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _lock() -> None:
    """同一时间只允许一个网页脚本在跑，两个同时操作会重复发。"""
    LOCK_FILE.parent.mkdir(exist_ok=True)
    if LOCK_FILE.exists():
        try:
            pid = int(LOCK_FILE.read_text().strip())
        except ValueError:
            pid = 0
        if pid and pid != os.getpid() and _alive(pid):
            raise RuntimeError(f"已经有一个 TikTok 网页脚本在运行（进程 {pid}），先在那个窗口按 Ctrl+C 停掉再跑。")
    LOCK_FILE.write_text(str(os.getpid()))


def run(posts: list[TikTokPost], timezone: str) -> None:
    from playwright.sync_api import sync_playwright
    _lock()
    try:
        _run(posts, timezone)
    finally:
        LOCK_FILE.unlink(missing_ok=True)


def _run(posts: list[TikTokPost], timezone: str) -> None:
    from playwright.sync_api import sync_playwright
    done = load_done()
    todo_posts = [p for p in posts if p.key not in done]
    if not todo_posts:
        print("清单里的都已经定时过了")
        return
    with sync_playwright() as pw:
        ctx = _open(pw, timezone)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(10_000)  # 任何一步最多等 10 秒，不再无限滚动重试
        try:
            for i, post in enumerate(todo_posts, start=1):
                print(f"\n[{i}/{len(todo_posts)}] {post.label()}")
                try:
                    manual = fill_one(page, post)
                except Exception as e:
                    print(f"  ✗ 失败：{e}\n    截图：{_snapshot(page, 'error')}")
                    if _ask("  按回车跳过这条继续，输入 q 退出：").strip().lower() == "q":
                        return
                    continue
                if manual:
                    print("  需要你手动补：" + "、".join(manual))
                print("  已填好，脚本不会点发布。请在浏览器里检查，然后自己点「Schedule / 定时发布」。")
                ans = _ask("  点完后输入 y 回车（记为已定时）；没发就直接回车；输入 q 退出：").strip().lower()
                if ans == "y":
                    mark_done(post.key, post.planned_at)
                    print("  已记下")
                elif ans == "q":
                    return
        finally:
            ctx.close()
