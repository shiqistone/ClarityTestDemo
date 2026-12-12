"""TikTok 官方 API 的最小封装：授权、换 token、草稿箱上传、查状态。

只用标准库，便于离线测试。接口文档：
- 授权（桌面版 PKCE）：https://developers.tiktok.com/docs/en/login-kit-desktop
- Token：https://developers.tiktok.com/docs/en/oauth-user-access-token-management
- 草稿箱上传：https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video
- 分片规则：https://developers.tiktok.com/docs/en/content-posting-api-media-transfer-guide
"""

from __future__ import annotations

import hashlib
import json
import secrets
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
INBOX_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
SCOPE = "user.info.basic,video.upload"

MB = 1024 * 1024
MIN_CHUNK = 5 * MB          # 每片至少 5MB（小于 5MB 的文件整个传）
MAX_CHUNK = 64 * MB         # 每片最多 64MB（最后一片可到 128MB）
CHUNK = 32 * MB             # 我们用 32MB 一片，网络断了重传代价小
MAX_CHUNKS = 1000
MAX_VIDEO = 4 * 1024 * MB   # 4GB

MIME = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}

# 状态里这些表示已经结束
DONE_STATUSES = {"SEND_TO_USER_INBOX", "PUBLISH_COMPLETE", "FAILED"}


class TikTokError(RuntimeError):
    def __init__(self, code: str, message: str, log_id: str = "", http_status: int = 0):
        self.code, self.log_id, self.http_status = code, log_id, http_status
        super().__init__(f"{code}: {message}" + (f"（log_id {log_id}）" if log_id else ""))


# ---------- PKCE ----------
_VERIFIER_CHARS = string.ascii_letters + string.digits + "-._~"


def new_code_verifier(length: int = 64) -> str:
    return "".join(secrets.choice(_VERIFIER_CHARS) for _ in range(length))


def code_challenge(verifier: str) -> str:
    # TikTok 桌面版要求 SHA256 的十六进制（不是常见的 base64url）
    return hashlib.sha256(verifier.encode("ascii")).hexdigest()


def authorize_url(client_key: str, redirect_uri: str, state: str, verifier: str) -> str:
    q = {
        "client_key": client_key,
        "scope": SCOPE,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge(verifier),
        "code_challenge_method": "S256",
    }
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


# ---------- 分片 ----------
@dataclass(frozen=True)
class ChunkPlan:
    video_size: int
    chunk_size: int
    total_chunk_count: int

    def ranges(self) -> list[tuple[int, int]]:
        """每片的 [起, 止]（含止），最后一片吃掉余数。"""
        out = []
        for i in range(self.total_chunk_count):
            start = i * self.chunk_size
            end = self.video_size - 1 if i == self.total_chunk_count - 1 else start + self.chunk_size - 1
            out.append((start, end))
        return out


def plan_chunks(size: int, chunk: int = CHUNK) -> ChunkPlan:
    if size <= 0:
        raise ValueError("视频文件是空的")
    if size > MAX_VIDEO:
        raise ValueError("视频超过 4GB，TikTok 不接受")
    if size <= MAX_CHUNK:
        return ChunkPlan(size, size, 1)
    chunk = max(MIN_CHUNK, min(chunk, MAX_CHUNK))
    count = size // chunk  # 官方规则：向下取整，余数并进最后一片
    if count > MAX_CHUNKS:
        raise ValueError("分片数超过 1000")
    return ChunkPlan(size, chunk, count)


# ---------- HTTP ----------
Opener = Callable[[urllib.request.Request, float], "urllib.response.addinfourl"]


def _default_open(req: urllib.request.Request, timeout: float):
    return urllib.request.urlopen(req, timeout=timeout)


class Client:
    def __init__(self, client_key: str, client_secret: str, opener: Optional[Opener] = None):
        self.client_key = client_key
        self.client_secret = client_secret
        self._open = opener or _default_open

    # 统一处理 {"data":..., "error":{"code":"ok"}} 的返回格式
    def _json(self, req: urllib.request.Request, timeout: float = 60) -> dict:
        try:
            with self._open(req, timeout) as resp:
                body = resp.read()
                status = getattr(resp, "status", 200)
        except urllib.error.HTTPError as e:
            body, status = e.read(), e.code
        try:
            data = json.loads(body or b"{}")
        except ValueError:
            raise TikTokError("bad_response", body[:200].decode("utf-8", "replace"), http_status=status)
        err = data.get("error")
        if isinstance(err, dict) and err.get("code") not in (None, "ok"):
            raise TikTokError(err.get("code", "error"), err.get("message", ""), err.get("log_id", ""), status)
        if "error" in data and isinstance(data["error"], str):  # OAuth 接口的错误格式
            raise TikTokError(data["error"], data.get("error_description", ""), data.get("log_id", ""), status)
        if status >= 400:
            raise TikTokError(f"http_{status}", str(data)[:200], http_status=status)
        return data

    # ----- OAuth -----
    def _token(self, form: dict) -> dict:
        form = {"client_key": self.client_key, "client_secret": self.client_secret, **form}
        req = urllib.request.Request(
            TOKEN_URL, data=urllib.parse.urlencode(form).encode(), method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        tok = self._json(req)
        tok["obtained_at"] = int(time.time())
        return tok

    def exchange_code(self, code: str, redirect_uri: str, verifier: str) -> dict:
        return self._token({"code": code, "grant_type": "authorization_code",
                            "redirect_uri": redirect_uri, "code_verifier": verifier})

    def refresh(self, refresh_token: str) -> dict:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    # ----- 上传 -----
    def _post(self, url: str, token: str, payload: dict) -> dict:
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode(), method="POST",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json; charset=UTF-8"})
        return self._json(req).get("data") or {}

    def inbox_init(self, token: str, plan: ChunkPlan) -> dict:
        return self._post(INBOX_INIT_URL, token, {"source_info": {
            "source": "FILE_UPLOAD",
            "video_size": plan.video_size,
            "chunk_size": plan.chunk_size,
            "total_chunk_count": plan.total_chunk_count,
        }})

    def put_chunks(self, upload_url: str, video: Path, plan: ChunkPlan,
                   progress: Optional[Callable[[int, int], None]] = None, retries: int = 3) -> None:
        mime = MIME.get(video.suffix.lower(), "video/mp4")
        with open(video, "rb") as f:
            for i, (start, end) in enumerate(plan.ranges(), start=1):
                f.seek(start)
                data = f.read(end - start + 1)
                for attempt in range(1, retries + 1):
                    req = urllib.request.Request(upload_url, data=data, method="PUT", headers={
                        "Content-Type": mime,
                        "Content-Length": str(len(data)),
                        "Content-Range": f"bytes {start}-{end}/{plan.video_size}",
                    })
                    try:
                        with self._open(req, 600) as resp:
                            resp.read()
                        break
                    except urllib.error.HTTPError as e:
                        if e.code == 403:
                            raise TikTokError("upload_url_expired", "上传地址已过期（1 小时有效），请重新运行", http_status=403)
                        if attempt == retries:
                            raise TikTokError(f"http_{e.code}", f"第 {i} 片上传失败", http_status=e.code)
                    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                        if attempt == retries:
                            raise TikTokError("network", f"第 {i} 片上传失败：{e}")
                    time.sleep(2 * attempt)
                if progress:
                    progress(i, plan.total_chunk_count)

    def status(self, token: str, publish_id: str) -> dict:
        return self._post(STATUS_URL, token, {"publish_id": publish_id})
