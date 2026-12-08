"""各平台上传器的公共部分：登录状态的保存和复用、截图、浏览器上下文。"""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from playwright.sync_api import BrowserContext, Page, Playwright

from ..models import VideoPost

ROOT = Path(__file__).resolve().parents[2]
AUTH_DIR = ROOT / "auth"
LOG_DIR = ROOT / "logs"


class LoginExpired(RuntimeError):
    pass


class Uploader(ABC):
    name: str = "base"
    login_url: str = ""
    # 登录成功后会跳到的页面（URL 中包含此片段即视为已登录）
    logged_in_marker: str = ""

    def __init__(self, pw: Playwright, headless: bool = False, timezone: str = "Asia/Shanghai",
                 slow_mo: int = 0):
        self.pw = pw
        self.headless = headless
        self.timezone = timezone
        self.slow_mo = slow_mo

    @property
    def state_file(self) -> Path:
        return AUTH_DIR / f"{self.name}.json"

    def _new_context(self, use_state: bool) -> BrowserContext:
        browser = self.pw.chromium.launch(
            headless=self.headless, slow_mo=self.slow_mo,
            # 可选：用环境变量指定本机 Chrome/Chromium 路径
            executable_path=os.environ.get("UPLOADER_CHROMIUM") or None,
        )
        kwargs = dict(locale="zh-CN", timezone_id=self.timezone,
                      viewport={"width": 1440, "height": 900})
        if use_state:
            if not self.state_file.is_file():
                raise LoginExpired(f"还没有保存过 {self.name} 的登录状态，请先运行 login")
            kwargs["storage_state"] = str(self.state_file)
        return browser.new_context(**kwargs)

    # ---------- 登录 ----------
    def login(self, timeout_s: int = 300) -> Path:
        """打开浏览器让你手动扫码登录，成功后保存登录状态到 auth/。"""
        ctx = self._new_context(use_state=False)
        page = ctx.new_page()
        page.goto(self.login_url)
        print(f"请在打开的浏览器里登录 {self.name}（{timeout_s // 60} 分钟内有效）…")
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            if self.is_logged_in(page):
                AUTH_DIR.mkdir(exist_ok=True)
                ctx.storage_state(path=str(self.state_file))
                print(f"登录成功，状态已保存到 {self.state_file}")
                ctx.browser.close()
                return self.state_file
            page.wait_for_timeout(2000)
        ctx.browser.close()
        raise TimeoutError("等待登录超时")

    def is_logged_in(self, page: Page) -> bool:
        return self.logged_in_marker in page.url and "login" not in page.url

    # ---------- 截图 ----------
    def snapshot(self, page: Page, tag: str) -> Path:
        LOG_DIR.mkdir(exist_ok=True)
        p = LOG_DIR / f"{self.name}-{datetime.now():%Y%m%d-%H%M%S}-{tag}.png"
        try:
            page.screenshot(path=str(p), full_page=True)
        except Exception:  # 截图失败不影响主流程
            pass
        return p

    # ---------- 上传 ----------
    @abstractmethod
    def upload(self, posts: list[VideoPost], publish: bool, on_done=None) -> None:
        """on_done(i)：第 i 条（从 0 数）成功提交后调用，用来记进度。"""
        ...
