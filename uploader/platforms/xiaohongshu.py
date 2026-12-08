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
    "cover_button": ["text=设置封面", "text=修改封面", "text=编辑封面", "text=选择封面"],
    "cover_upload_tab": ["text=上传封面", "text=本地上传"],
    "cover_file_input": [".el-dialog input[type=file]", "[role=dialog] input[type=file]",
                         "input[type=file][accept*='image']"],
    "cover_confirm": ["[role=dialog] button:has-text('确定')", "button:has-text('确定')",
                      "button:has-text('完成')"],
    "schedule_toggle": ["text=定时发布"],
    "schedule_input": ["input[placeholder*='日期']", "input[placeholder*='时间']",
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

    upload_timeout_ms = 15 * 60 * 1000  # 大视频转码可能很慢

    def upload(self, posts: list[VideoPost], publish: bool) -> None:
        ctx = self._new_context(use_state=True)
        page = ctx.new_page()
        try:
            for i, post in enumerate(posts, start=1):
                print(f"\n[{i}/{len(posts)}] {post.label()}")
                try:
                    self._upload_one(page, post, publish)
                except Exception as e:
                    shot = self.snapshot(page, f"error-{i}")
                    print(f"  ✗ 失败：{e}\n    截图：{shot}")
                    raise
            # 登录状态可能被刷新，存回去
            ctx.storage_state(path=str(self.state_file))
            if not publish and not self.headless:
                input("\n演练模式：内容已填好但没有发布。检查完浏览器后按回车关闭…")
        finally:
            ctx.browser.close()

    # ---------- 单条 ----------
    def _upload_one(self, page: Page, post: VideoPost, publish: bool) -> None:
        page.goto(PUBLISH_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        if "login" in page.url:
            raise LoginExpired("登录已失效，请重新运行：python -m uploader login xiaohongshu")

        if exists(page, "video_tab", timeout=5000):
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

        if post.schedule_at:
            print(f"  设置定时：{post.schedule_at:%Y-%m-%d %H:%M}")
            self._set_schedule(page, post)

        shot = self.snapshot(page, "filled")
        print(f"  已填好，截图：{shot}")

        if not publish:
            print("  演练模式，不点发布")
            return

        find(page, "publish_button").click()
        try:
            find(page, "publish_success", timeout=30_000)
        except PWTimeout:
            # 有时成功后直接跳转到笔记管理页
            if "publish/publish" in page.url:
                raise RuntimeError("点了发布但没看到成功提示，请看截图确认")
        print("  ✓ 已提交" + ("（定时）" if post.schedule_at else ""))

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
        find(page, "cover_button").click()
        page.wait_for_timeout(1000)
        if exists(page, "cover_upload_tab", timeout=3000):
            find(page, "cover_upload_tab").click()
        find(page, "cover_file_input", state="attached").set_input_files(str(post.cover))
        page.wait_for_timeout(3000)
        find(page, "cover_confirm").click()
        page.wait_for_timeout(1500)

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
