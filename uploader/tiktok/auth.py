"""开发者应用的 key/secret 和你的授权 token，都只存在本机 auth/ 目录（已在 .gitignore）。"""

from __future__ import annotations

import http.server
import json
import os
import secrets
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Optional

from .api import Client, authorize_url, new_code_verifier

ROOT = Path(__file__).resolve().parents[2]
AUTH_DIR = ROOT / "auth"
APP_FILE = AUTH_DIR / "tiktok_app.json"      # {"client_key": "...", "client_secret": "..."}
TOKEN_FILE = AUTH_DIR / "tiktok_token.json"

# 要在 TikTok 开发者后台 Login Kit → Desktop 的 Redirect URI 里原样填这个
REDIRECT_PORT = 3455
REDIRECT_URI = f"http://127.0.0.1:{REDIRECT_PORT}/callback/"
# 备用：后台只允许 https 回调时，用 GitHub Pages 上的页面显示授权结果，你复制回命令行
PAGES_REDIRECT_URI = "https://shiqistone.github.io/ClarityTestDemo/callback/"

REFRESH_MARGIN = 10 * 60  # access token 剩不到 10 分钟就刷新


class AuthError(RuntimeError):
    pass


def load_app(app_file: Path = APP_FILE) -> tuple[str, str]:
    key = os.environ.get("TIKTOK_CLIENT_KEY")
    secret = os.environ.get("TIKTOK_CLIENT_SECRET")
    if key and secret:
        return key.strip(), secret.strip()
    if app_file.is_file():
        d = json.loads(app_file.read_text(encoding="utf-8-sig"))  # 记事本可能带 BOM
        key, secret = str(d.get("client_key", "")).strip(), str(d.get("client_secret", "")).strip()
        if any(not v.isascii() or " " in v for v in (key, secret)):
            raise AuthError(f"{app_file} 里还是占位文字或带了空格，请粘贴沙盒页面上的 Client key / Client secret")
        if key and secret:
            if not key.startswith("sb"):
                print("提醒：沙盒的 Client key 一般以 sb 开头；你填的可能是 Production 的 key，未审核的应用用不了。")
            return key, secret
    raise AuthError(
        f"找不到 TikTok 应用的 client_key/client_secret。\n"
        f"请在本机新建 {app_file}，内容：{{\"client_key\": \"...\", \"client_secret\": \"...\"}}\n"
        f"（或设置环境变量 TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET）。这个文件不会被提交。")


def save_token(tok: dict, token_file: Path = TOKEN_FILE) -> None:
    token_file.parent.mkdir(exist_ok=True)
    token_file.write_text(json.dumps(tok, ensure_ascii=False, indent=2), encoding="utf-8")


def load_token(token_file: Path = TOKEN_FILE) -> dict:
    if not token_file.is_file():
        raise AuthError("还没授权过 TikTok，请先运行：python -m uploader tiktok login")
    return json.loads(token_file.read_text(encoding="utf-8"))


def access_token(client: Client, token_file: Path = TOKEN_FILE, now: Optional[float] = None) -> str:
    """返回可用的 access token，快过期就自动刷新（refresh token 一年有效）。"""
    tok = load_token(token_file)
    now = now or time.time()
    got = tok.get("obtained_at", 0)
    if now < got + int(tok.get("expires_in", 0)) - REFRESH_MARGIN:
        return tok["access_token"]
    if now >= got + int(tok.get("refresh_expires_in", 0)):
        raise AuthError("TikTok 授权已过期（超过一年），请重新运行：python -m uploader tiktok login")
    new = client.refresh(tok["refresh_token"])
    save_token(new, token_file)
    return new["access_token"]


def parse_pasted(text: str) -> dict:
    """从粘贴回来的回调网址（或其中的查询串）里取出 code/state/error。"""
    text = text.strip()
    query = urllib.parse.urlparse(text).query if "?" in text else text
    return {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}


def _finish(client: Client, result: dict, state: str, redirect_uri: str, verifier: str) -> dict:
    if not result:
        raise AuthError("等待授权超时")
    if result.get("state") != state:
        raise AuthError("授权回调的 state 不匹配，已忽略（可能不是本次登录）")
    if "code" not in result:
        raise AuthError(f"授权失败：{result.get('error')} {result.get('error_description', '')}")
    tok = client.exchange_code(result["code"], redirect_uri, verifier)
    if "video.upload" not in tok.get("scope", ""):
        raise AuthError(f"授权里没有 video.upload 权限（拿到的是 {tok.get('scope')}），请检查开发者后台的产品和权限")
    save_token(tok)
    return tok


def login_paste(client: Client, redirect_uri: str = PAGES_REDIRECT_URI, read=input) -> dict:
    """备用登录：回调到 https 页面，页面显示结果，你把整段复制回来。"""
    verifier = new_code_verifier()
    state = secrets.token_urlsafe(16)
    url = authorize_url(client.client_key, redirect_uri, state, verifier)
    print("请在打开的浏览器里登录 TikTok 并点「授权」。如果浏览器没自动打开，复制这个链接：\n" + url)
    webbrowser.open(url)
    text = read("授权后页面上会显示一段网址，复制过来粘贴到这里，按回车：\n> ")
    return _finish(client, parse_pasted(text), state, redirect_uri, verifier)


def login(client: Client, timeout_s: int = 300) -> dict:
    """打开浏览器让你在 TikTok 官方页面授权，本机 127.0.0.1:3455 接收回调。"""
    verifier = new_code_verifier()
    state = secrets.token_urlsafe(16)
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urllib.parse.urlparse(self.path)
            if not u.path.startswith("/callback"):
                self.send_response(404); self.end_headers(); return
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            result.update(q)
            ok = "code" in q and q.get("state") == state
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "授权成功，可以关掉这个页面回到命令行。" if ok else "授权没有完成，请回到命令行查看原因。"
            self.wfile.write(f"<p style='font-size:20px'>{msg}</p>".encode("utf-8"))

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", REDIRECT_PORT), Handler)
    srv.timeout = 2
    url = authorize_url(client.client_key, REDIRECT_URI, state, verifier)
    print("请在打开的浏览器里登录 TikTok 并点「授权」。如果浏览器没自动打开，复制这个链接：\n" + url)
    webbrowser.open(url)
    deadline = time.time() + timeout_s
    try:
        while not result and time.time() < deadline:
            srv.handle_request()
    finally:
        srv.server_close()
    return _finish(client, result, state, REDIRECT_URI, verifier)
