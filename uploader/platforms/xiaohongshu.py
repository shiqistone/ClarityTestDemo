"""小红书创作者中心（creator.xiaohongshu.com）视频上传。

注意：页面结构会变。所有元素定位都集中在下面的 SEL 里，每项给了几个候选，
按顺序尝试第一个能找到的。页面改版时通常只需要改 SEL。
这些定位来自公开教程和页面上的中文文案，尚未在真实账号上验证。
"""

from __future__ import annotations

import re
import time
from typing import Iterable

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PWTimeout

from ..models import VideoPost
from .base import LoginExpired, Uploader

PUBLISH_URL = "https://creator.xiaohongshu.com/publish/publish?source=official"
LOGIN_URL = "https://creator.xiaohongshu.com/login"

SEL = {
    "video_tab": ["text=上传视频"],
    "file_input": ["input[type=file][accept*='video']", "input.upload-input", "input[type=file]"],
    # 视频传完后会出现“重新上传”，或者标题框出现
    "upload_done": ["text=重新上传", "text=上传成功"],
    "upload_failed": ["text=上传失败"],
    "title": ["input[placeholder*='填写标题']", "input[placeholder*='标题']", ".title-container input"],
    "editor": ["div.tiptap.ProseMirror", ".ql-editor", "[contenteditable='true']"],
    "topic_suggestion": ["#creator-editor-topic-container .item", ".publish-topic-item",
                         "[class*='topic'] [class*='item']"],
    # 封面（2026-12-08 在 RedNote 发布页核对过）：左边大封面框悬停出现「编辑封面」，
    # 点开是 d-modal 对话框，页签「截取封面 / 上传封面」，上传后点底部红色「确定」
    "cover_button": [".cover-plugin-preview .cover-edit-entry", "text=编辑封面", "text=设置封面",
                     "text=修改封面", "text=选择封面"],
    "cover_box": [".cover-plugin-preview .cover .default", ".cover-plugin-preview .cover"],
    "cover_upload_tab": [".d-modal-content >> text=上传封面", "text=上传封面", "text=本地上传"],
    "cover_file_input": [".d-modal-content input[type=file][accept*='image']",
                         ".el-dialog input[type=file]", "[role=dialog] input[type=file]",
                         "input[type=file][accept*='image']"],
    "cover_confirm": [".d-modal-footer button.btn-confirm", ".d-modal-footer button:has-text('确定')",
                      "[role=dialog] button:has-text('确定')", "button:has-text('完成')"],
    # 「合集」一栏：右边「选择 ▾」按钮，点开是贴在下面的小下拉，列出已有合集名字，最底下一个「创建」按钮
    # 页面刚加载时按钮可能先显示「创建」，合集列表加载完才变成「选择」
    "collection_row": [".collection-plugin-wrapper"],
    "collection_button": [".collection-plugin-wrapper .collection-plugin-button"],
    "schedule_toggle": [".post-time-switch-container .d-switch", "text=定时发布"],
    "schedule_input": ["input[placeholder='选择日期和时间']", "input[placeholder*='日期']","input[placeholder*='时间']",
                       ".date-picker input", ".el-date-editor input"],
    "publish_button": ["button:has-text('定时发布')", "button:has-text('发布')"],
    "publish_success": ["text=发布成功", "text=已发布", "text=定时发布成功"],
}


def find(page: Page, key: str, timeout: int = 10_000, state: str = "visible") -> Locator:
    """按 SEL[key] 的候选顺序找第一个元素。找不到抛出 PWTimeout，信息里带上 key。"""
    cands: Iterable[str] = SEL[key]
    per = max(timeout // max(len(SEL[key]), 1), 1500)
    last_err = None
    for css in cands:
        loc = page.locator(css).first
        try:
            loc.wait_for(state=state, timeout=per)
            return loc
        except PWTimeout as e:
            last_err = e
    raise PWTimeout(f"找不到元素 [{key}]，候选：{SEL[key]}") from last_err


def exists(page: Page, key: str, timeout: int = 1500) -> bool:
    try:
        find(page, key, timeout=timeout)
        return True
    except PWTimeout:
        return False


class XiaohongshuUploader(Uploader):
    name = "xiaohongshu"
    login_url = LOGIN_URL
    logged_in_marker = "creator.xiaohongshu.com"

    publish_url = PUBLISH_URL
    note_manager_url = "https://creator.xiaohongshu.com/new/note-manager"
    upload_timeout_ms = 15 * 60 * 1000  # 大视频转码可能很慢

    def upload(self, posts: list[VideoPost], publish: bool, on_done=None) -> None:
        ctx = self._new_context(use_state=True)
        page = ctx.new_page()
        try:
            for i, post in enumerate(posts, start=1):
                print(f"\n[{i}/{len(posts)}] {post.label()}")
                try:
                    self._upload_one(page, post, publish)
                    if on_done:
                        on_done(i - 1)  # 成功一条就记一条，中途失败也不会重复发
                except Exception as e:
                    shot = self.snapshot(page, f"error-{i}")
                    print(f"  ✗ 失败：{e}\n    截图：{shot}")
                    raise
            # 登录状态可能被刷新，存回去
            ctx.storage_state(path=str(self.state_file))
            if not publish and not self.headless:
                try:
                    input("\n演练模式：内容已填好但没有发布。检查完浏览器后按回车关闭…")
                except EOFError:  # 不是在终端里运行（比如由别的程序调用），就直接关
                    pass
        finally:
            ctx.browser.close()

    # ---------- 单条 ----------
    def _upload_one(self, page: Page, post: VideoPost, publish: bool) -> None:
        page.goto(self.publish_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if "login" in page.url:
            raise LoginExpired(f"登录已失效，请重新运行：python -m uploader login {self.name}")

        # 发布页默认就停在视频页签，选中的页签会挡住点击；只有没有上传框时才切换
        try:
            find(page, "file_input", state="attached", timeout=6000)
            on_video_tab = True
        except PWTimeout:
            on_video_tab = False
        if not on_video_tab and exists(page, "video_tab", timeout=5000):
            find(page, "video_tab").click()
            page.wait_for_timeout(500)

        print("  上传视频…")
        find(page, "file_input", state="attached").set_input_files(str(post.video))
        self._wait_upload(page)

        print("  填写标题和正文…")
        title = find(page, "title")
        title.click()
        title.fill(post.title)

        editor = find(page, "editor")
        editor.click()
        if post.description:
            page.keyboard.insert_text(post.description)

        for topic in post.topics:
            self._add_topic(page, topic)

        if post.cover:
            print("  设置封面…")
            self._set_cover(page, post)

        if post.collection:
            print(f"  放进合集：{post.collection}")
            try:
                self._set_collection(page, post.collection)
            except Exception as e:
                if publish:
                    raise
                print(f"  ! 演练：{e}（正式发布时会停下）")
                page.keyboard.press("Escape")

        if post.schedule_at:
            print(f"  设置定时：{post.schedule_at:%Y-%m-%d %H:%M}")
            self._set_schedule(page, post)

        if post.ai_content:
            print("  声明含 AI 合成内容…")
            page.get_by_text("添加内容类型声明").first.click()
            page.get_by_text("笔记含AI合成内容", exact=True).first.click()
            page.wait_for_timeout(800)

        shot = self.snapshot(page, "filled")
        print(f"  已填好，截图：{shot}")

        if not publish:
            print("  演练模式，不点发布")
            return

        self._click_publish(page, post)
        try:
            find(page, "publish_success", timeout=30_000)
        except PWTimeout:
            # 有时成功后直接跳转到笔记管理页
            if "publish/publish" in page.url:
                raise RuntimeError("点了发布但没看到成功提示，请看截图确认")
        print("  ✓ 已提交" + ("（定时）" if post.schedule_at else ""))

    def _click_publish(self, page: Page, post: VideoPost) -> None:
        # 底部按钮是 <xhs-publish-btn>（封闭的 shadow DOM），里面的按钮选不到，
        # 只能按位置点：两个按钮居中排列，右边是发布
        bar = page.locator("xhs-publish-btn")
        if bar.count() == 0:
            find(page, "publish_button").click()
            return
        expected = "定时发布" if post.schedule_at else "发布"
        actual = bar.get_attribute("submit-text")
        if actual != expected or bar.get_attribute("submit-disabled") != "false":
            raise RuntimeError(f"发布按钮状态不对（文字 {actual!r}，应为 {expected!r}），没有点击")
        box = bar.bounding_box()
        # 修改已有笔记（publish/update 页）底部只有一个按钮，居中；新发布页是「暂存离开」+「发布」两个
        dx = 0 if "publish/update" in page.url else 72
        page.mouse.click(box["x"] + box["width"] / 2 + dx, box["y"] + box["height"] / 2)

    def _wait_upload(self, page: Page) -> None:
        deadline = time.monotonic() + self.upload_timeout_ms / 1000
        while time.monotonic() < deadline:
            if exists(page, "upload_failed", timeout=500):
                raise RuntimeError("小红书提示视频上传失败")
            if exists(page, "upload_done", timeout=500):
                print("  视频上传完成")
                return
            page.wait_for_timeout(3000)
        raise TimeoutError("视频上传超时")

    def _add_topic(self, page: Page, topic: str) -> None:
        # 在正文末尾输入 #话题，等下拉框出现后选第一项，这样才会变成可点击的话题标签
        # 点过候选项后焦点可能离开编辑器，所以每次先点回编辑器并移到末尾
        find(page, "editor").click()
        page.keyboard.press("Control+End")
        page.keyboard.type(" #" + topic, delay=80)
        page.wait_for_timeout(1500)
        try:
            item = find(page, "topic_suggestion", timeout=4000)
            item.click()
        except PWTimeout:
            print(f"  ! 话题 #{topic} 没出现候选，保留为普通文字")
            page.keyboard.type(" ")
        page.wait_for_timeout(300)

    def _set_cover(self, page: Page, post: VideoPost) -> None:
        # 「编辑封面」只在鼠标悬停封面框时显示，先悬停再点
        try:
            find(page, "cover_box", timeout=5000).hover()
            page.wait_for_timeout(500)
        except PWTimeout:
            pass
        find(page, "cover_button", state="attached").click(force=True)
        page.wait_for_timeout(1500)
        if exists(page, "cover_upload_tab", timeout=3000):
            find(page, "cover_upload_tab").click()
            page.wait_for_timeout(1000)
        find(page, "cover_file_input", state="attached").set_input_files(str(post.cover))
        page.wait_for_timeout(4000)
        find(page, "cover_confirm").click()
        try:
            page.locator(".d-modal-footer").first.wait_for(state="hidden", timeout=15_000)
        except PWTimeout:
            raise RuntimeError("点了封面「确定」但对话框没关，请看截图")
        page.wait_for_timeout(1000)

    def _set_collection(self, page: Page, name: str) -> None:
        """在发布页「合集」一栏选中已有的合集。合集要事先在 App 或网页里建好、名字一字不差。
        找不到就报错不发布，免得两个系列混在一起。"""
        row = find(page, "collection_row")
        row.scroll_into_view_if_needed()
        # 等合集列表加载完：加载前右边是另一个「创建」按钮（没有 collection-plugin-button），
        # 加载完才换成「选择 ▾」。一直是「创建」说明账号里没有合集或没加载出来，不能点，点了会新建
        btn = page.locator(SEL["collection_button"][0]).first
        for _ in range(40):
            try:
                if btn.is_visible() and "选择" in btn.inner_text():
                    break
            except Exception:
                pass
            page.wait_for_timeout(500)
        else:
            raise RuntimeError(f"账号里还没有合集，请先在 RedNote 里建好「{name}」（名字要一字不差）")
        btn.click()
        page.wait_for_timeout(1000)
        # 下拉挂在页面末尾，名字可能和账号名、正文重复，所以取最后一个可见的
        opt = page.get_by_text(name, exact=True).locator("visible=true")
        try:
            opt.last.wait_for(state="visible", timeout=5000)
        except PWTimeout:
            page.keyboard.press("Escape")
            raise RuntimeError(f"合集里没找到「{name}」，请先在 RedNote 里建好这个合集（名字要一字不差）")
        opt.last.click()
        page.wait_for_timeout(800)
        if name not in row.inner_text():
            raise RuntimeError(f"选了合集「{name}」但「合集」一栏没显示它，请看截图")

    def _set_schedule(self, page: Page, post: VideoPost) -> None:
        assert post.schedule_at is not None
        find(page, "schedule_toggle").click()
        page.wait_for_timeout(800)
        box = find(page, "schedule_input")
        box.click()
        box.fill(post.schedule_at.strftime("%Y-%m-%d %H:%M"))
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        value = box.input_value()
        if not re.search(post.schedule_at.strftime("%Y-%m-%d"), value or ""):
            raise RuntimeError(f"定时时间没有填进去（输入框当前值：{value!r}），请看截图")


class RednoteUploader(XiaohongshuUploader):
    """RedNote（小红书国际版）创作者中心：页面和小红书一样，只是域名不同。"""
    name = "rednote"
    login_url = "https://creator.rednote.com/login?source=official"
    logged_in_marker = "creator.rednote.com"
    publish_url = "https://creator.rednote.com/publish/publish?source=official"
    note_manager_url = "https://creator.rednote.com/new/note-manager"


# ---------- 审核状态 ----------
# 笔记管理接口 /api/galaxy/v2/creator/note/user/posted 返回的 tab_status（2026-12-08 在 RedNote 上对照页签核对）
REVIEW_STATES = {1: "已发布", 2: "审核中", 3: "未通过", 4: "定时发布"}


def fetch_notes(uploader: "XiaohongshuUploader") -> list[dict]:
    """打开笔记管理，依次切换各页签并滚到底，收集接口返回的全部笔记。只看，不点编辑/删除。
    每条加上 review（中文状态）；未通过的 reason 来自「查看修改建议」里的同一份文字（modify_advice）。"""
    ctx = uploader._new_context(use_state=True)
    page = ctx.new_page()
    hits = []
    page.on("response", lambda r: hits.append(r) if "note/user/posted" in r.url else None)
    try:
        for attempt in range(5):
            try:
                page.goto(uploader.note_manager_url, wait_until="domcontentloaded", timeout=60_000)
                break
            except Exception:
                if attempt == 4:
                    raise
                page.wait_for_timeout(10_000)
        page.wait_for_timeout(6000)
        if "login" in page.url:
            raise LoginExpired(f"登录已失效，请重新运行：python -m uploader login {uploader.name}")

        def scroll_to_end() -> None:
            for _ in range(8):
                page.mouse.move(670, 600)
                page.mouse.wheel(0, 3000)
                page.evaluate("() => document.querySelectorAll('*').forEach(e => {"
                              " if (e.scrollHeight > e.clientHeight + 50) e.scrollTop = e.scrollHeight })")
                page.wait_for_timeout(2000)

        scroll_to_end()
        for tab in REVIEW_STATES.values():
            try:
                page.get_by_text(tab, exact=True).first.click(timeout=5000)
            except PWTimeout:
                continue
            page.wait_for_timeout(3000)
            scroll_to_end()
        notes: dict[str, dict] = {}
        for r in hits:
            try:
                for n in r.json()["data"]["notes"]:
                    notes[n["id"]] = n
            except Exception:
                pass
    finally:
        ctx.browser.close()
    out = []
    for n in notes.values():
        n = dict(n)
        n["review"] = REVIEW_STATES.get(n.get("tab_status"), f"未知({n.get('tab_status')})")
        sp = n.get("schedule_post_time") or 0
        n["schedule_ts"] = sp / 1000 if sp > 1e11 else (sp or None)
        if n.get("tab_status") == 3:
            parts = [n.get("punish_reason") or "", n.get("modify_advice") or "", n.get("permission_msg") or ""]
            n["reason"] = "\n".join(p for p in parts if p and p != "/").strip()
        out.append(n)
    return out
