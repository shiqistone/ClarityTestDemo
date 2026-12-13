import hashlib
import io
import json
import urllib.request
from datetime import datetime, timedelta

import pytest

from uploader.config import ConfigError
from uploader.tiktok import api, auth
from uploader.tiktok.cli import pick, quota_left
from uploader.tiktok.manifest import build_caption, caption_length, load_tiktok_manifest

MB = 1024 * 1024


def test_pkce_is_hex_sha256():
    v = api.new_code_verifier()
    assert 43 <= len(v) <= 128
    assert api.code_challenge(v) == hashlib.sha256(v.encode()).hexdigest()
    url = api.authorize_url("ck", "http://127.0.0.1:3455/callback/", "st", v)
    assert "code_challenge_method=S256" in url and "video.upload" in url.replace("%2C", ",")


@pytest.mark.parametrize("size,chunk,count", [
    (3 * MB, 3 * MB, 1),            # 小于 5MB 整个传
    (64 * MB, 64 * MB, 1),          # 不超过 64MB 一片
    (100 * MB, 32 * MB, 3),         # 余数并进最后一片
    (1000 * MB, 32 * MB, 31),
])
def test_plan_chunks(size, chunk, count):
    p = api.plan_chunks(size)
    assert (p.chunk_size, p.total_chunk_count) == (chunk, count)
    r = p.ranges()
    assert r[0][0] == 0 and r[-1][1] == size - 1
    assert all(b + 1 == c for (_, b), (c, _) in zip(r, r[1:]))
    assert r[-1][1] - r[-1][0] + 1 <= 128 * MB


def test_plan_chunks_rejects_empty_and_huge():
    with pytest.raises(ValueError):
        api.plan_chunks(0)
    with pytest.raises(ValueError):
        api.plan_chunks(5 * 1024 * MB)


def test_caption():
    c = build_caption("Title", "Desc", ["math", "big sky"])
    assert c == "Title\n\nDesc\n\n#math #bigsky"
    assert caption_length("😀") == 2


def test_manifest(tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "b.mov").write_bytes(b"x")
    p = tmp_path / "t.yaml"
    p.write_text("""
posts:
  - video: a.mp4
    title: T
    topics: "#a，b"
    planned_at: 2026-12-20 18:00
  - video: b.mov
    caption: "hello #x"
""", encoding="utf-8")
    m = load_tiktok_manifest(p)
    assert m.timezone == "Europe/Vienna"
    assert m.posts[0].caption == "T\n\n#a #b"
    assert m.posts[0].planned_at == datetime(2026, 12, 20, 18, 0)
    assert m.posts[1].caption == "hello #x"


def test_manifest_errors(tmp_path):
    (tmp_path / "a.avi").write_bytes(b"x")
    p = tmp_path / "t.yaml"
    p.write_text("posts:\n  - video: a.avi\n    caption: " + "x" * 2201 + "\n  - video: missing.mp4\n", encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_tiktok_manifest(p)
    msg = str(e.value)
    assert "mp4" in msg and "2200" in msg and "找不到" in msg


def test_quota_and_pick(tmp_path):
    now = datetime(2026, 12, 12, 12, 0)
    recs = [{"key": f"v{i}.mp4", "sent_at": (now - timedelta(hours=h)).isoformat(), "status": "SEND_TO_USER_INBOX"}
            for i, h in enumerate([1, 2, 30])]
    assert quota_left(recs, now) == 3
    for n in ("v0.mp4", "v9.mp4", "v8.mp4"):
        (tmp_path / n).write_bytes(b"x")
    p = tmp_path / "t.yaml"
    p.write_text("""
posts:
  - {video: v0.mp4, caption: a}
  - {video: v9.mp4, caption: b}
  - {video: v8.mp4, caption: c, planned_at: 2026-12-13 10:00}
""", encoding="utf-8")
    todo = pick(load_tiktok_manifest(p).posts, recs, 5)
    assert [t.key for t in todo] == ["v8.mp4", "v9.mp4"]  # 已传的跳过，有计划时间的排前面


class FakeResp(io.BytesIO):
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): pass


def test_client_upload_flow(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"a" * 1000)
    calls = []

    def opener(req: urllib.request.Request, timeout):
        calls.append(req)
        if req.full_url == api.INBOX_INIT_URL:
            body = json.loads(req.data)
            assert body["source_info"] == {"source": "FILE_UPLOAD", "video_size": 1000,
                                           "chunk_size": 1000, "total_chunk_count": 1}
            return FakeResp(json.dumps({"data": {"publish_id": "p1", "upload_url": "https://up/x"},
                                        "error": {"code": "ok"}}).encode())
        if req.full_url == "https://up/x":
            assert req.get_header("Content-range") == "bytes 0-999/1000"
            assert len(req.data) == 1000
            return FakeResp(b"")
        if req.full_url == api.STATUS_URL:
            return FakeResp(json.dumps({"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}}).encode())
        raise AssertionError(req.full_url)

    c = api.Client("ck", "cs", opener=opener)
    plan = api.plan_chunks(1000)
    init = c.inbox_init("tok", plan)
    c.put_chunks(init["upload_url"], video, plan)
    assert c.status("tok", "p1")["status"] == "SEND_TO_USER_INBOX"
    assert calls[0].get_header("Authorization") == "Bearer tok"


def test_api_error_raises():
    def opener(req, timeout):
        return FakeResp(json.dumps({"data": {}, "error": {"code": "spam_risk_too_many_pending_share",
                                                          "message": "too many", "log_id": "L"}}).encode())
    with pytest.raises(api.TikTokError, match="spam_risk"):
        api.Client("ck", "cs", opener=opener).status("t", "p")


def test_token_refresh(tmp_path):
    f = tmp_path / "tok.json"
    auth.save_token({"access_token": "old", "refresh_token": "r", "expires_in": 86400,
                     "refresh_expires_in": 31536000, "obtained_at": 1000}, f)

    class C:
        def refresh(self, rt):
            assert rt == "r"
            return {"access_token": "new", "refresh_token": "r2", "expires_in": 86400,
                    "refresh_expires_in": 31536000, "obtained_at": 999999}

    assert auth.access_token(C(), f, now=2000) == "old"
    assert auth.access_token(C(), f, now=1000 + 86400) == "new"
    assert json.loads(f.read_text())["refresh_token"] == "r2"


def test_login_paste(tmp_path, monkeypatch):
    monkeypatch.setattr(auth.secrets, "token_urlsafe", lambda n: "ST")
    monkeypatch.setattr(auth.webbrowser, "open", lambda u: None)
    saved = {}
    monkeypatch.setattr(auth, "save_token", lambda tok, f=None: saved.update(tok))

    class C:
        client_key = "ck"
        def exchange_code(self, code, ru, v):
            assert code == "AB*C" and ru == auth.PAGES_REDIRECT_URI and len(v) >= 43
            return {"access_token": "a", "scope": "user.info.basic,video.upload"}

    pasted = auth.PAGES_REDIRECT_URI + "?code=AB%2AC&scopes=video.upload&state=ST"
    auth.login_paste(C(), read=lambda prompt: pasted)
    assert saved["access_token"] == "a"
    with pytest.raises(auth.AuthError, match="state"):
        auth.login_paste(C(), read=lambda prompt: pasted.replace("ST", "XX"))


def test_cover_and_schedule_window(tmp_path):
    from uploader.tiktok.manifest import schedule_problems
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "c.jpg").write_bytes(b"x")
    p = tmp_path / "t.yaml"
    p.write_text("""
posts:
  - {key: soon, video: a.mp4, caption: x, cover: c.jpg, planned_at: 2026-12-13 12:05}
  - {key: ok, video: a.mp4, caption: x, planned_at: 2026-12-15 20:00}
  - {key: far, video: a.mp4, caption: x, planned_at: 2026-12-30 20:00}
  - {key: none, video: a.mp4, caption: x}
""", encoding="utf-8")
    m = load_tiktok_manifest(p)
    assert m.posts[0].cover == tmp_path / "c.jpg"
    probs = schedule_problems(m.posts, datetime(2026, 12, 13, 12, 0))
    assert [x.split("：")[0] for x in probs] == ["soon", "far"]


def test_web_done_record(tmp_path):
    from uploader.tiktok import web
    f = tmp_path / "d.json"
    web.mark_done("A1", datetime(2026, 12, 14, 20, 0), f)
    assert web.load_done(f)["A1"]["scheduled_for"] == "2026-12-14 20:00"
