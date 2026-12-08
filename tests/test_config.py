from datetime import datetime
from pathlib import Path

import pytest

from uploader.config import ConfigError, load_manifest

NOW = datetime(2026, 12, 8, 12, 0)


def write(tmp_path: Path, body: str) -> Path:
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "c.jpg").write_bytes(b"x")
    p = tmp_path / "posts.yaml"
    p.write_text(body, encoding="utf-8")
    return p


def test_valid_manifest(tmp_path):
    p = write(tmp_path, """
posts:
  - video: a.mp4
    title: 标题
    description: 正文
    topics: "#日落，旅行, 日落"
    cover: c.jpg
    schedule_at: 2026-12-10 20:00
""")
    m = load_manifest(p, now=NOW)
    post = m.posts[0]
    assert post.video == tmp_path / "a.mp4"
    assert post.topics == ["日落", "旅行"]
    assert post.cover == tmp_path / "c.jpg"
    assert post.schedule_at == datetime(2026, 12, 10, 20, 0)
    assert m.timezone == "Asia/Shanghai"


def test_title_too_long(tmp_path):
    p = write(tmp_path, "posts:\n  - video: a.mp4\n    title: " + "字" * 21 + "\n")
    with pytest.raises(ConfigError, match="超过小红书上限"):
        load_manifest(p, now=NOW)


def test_missing_file_and_title(tmp_path):
    p = write(tmp_path, "posts:\n  - video: nope.mp4\n")
    with pytest.raises(ConfigError) as e:
        load_manifest(p, now=NOW)
    assert "找不到视频文件" in str(e.value) and "缺少 title" in str(e.value)


def test_schedule_too_soon(tmp_path):
    p = write(tmp_path, "posts:\n  - video: a.mp4\n    title: t\n    schedule_at: 2026-12-08 12:30\n")
    with pytest.raises(ConfigError, match="不到 1 小时"):
        load_manifest(p, now=NOW)


def test_schedule_far_warns(tmp_path):
    p = write(tmp_path, "posts:\n  - video: a.mp4\n    title: t\n    schedule_at: 2027-01-30 20:00\n")
    m = load_manifest(p, now=NOW)
    assert any("14 天" in w for w in m.warnings)


def test_bad_time_format(tmp_path):
    p = write(tmp_path, "posts:\n  - video: a.mp4\n    title: t\n    schedule_at: 明天晚上\n")
    with pytest.raises(ConfigError, match="时间格式不对"):
        load_manifest(p, now=NOW)


def test_example_manifest_parses():
    root = Path(__file__).resolve().parents[1]
    m = load_manifest(root / "examples" / "posts.example.yaml", now=NOW, check_files=False)
    assert len(m.posts) == 2
