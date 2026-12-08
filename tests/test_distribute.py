import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from uploader.distribute.planner import (DONE, NEEDS_EDIT, PLANNED, SKIP, assign_slots, due, load_config,
                                         load_queue, save_queue, sync)
from uploader.distribute.sources import scan_onenumbersky, scan_wanwu

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 8, 20, 0)


def make_wanwu(root: Path, name: str, scheduled_at: str, title: str) -> None:
    d = root / name
    (d / "publish").mkdir(parents=True)
    (d / "a.mp4").write_bytes(b"x")
    (d / "publish" / "youtube.json").write_text(json.dumps({
        "movie": name.split("_", 1)[1], "video_file": str(d / "a.mp4"),
        "thumbnail_file": str(d / "publish" / "thumbnail.jpg"), "title": title,
        "description": "第一段。\n\n⏱ 章节\n{chapters}\n📝 歌词\n..."}, ensure_ascii=False), encoding="utf-8")
    (d / "publish" / "youtube_result.json").write_text(json.dumps({
        "video_id": "id_" + name, "scheduled_at": scheduled_at}), encoding="utf-8")


def make_ons(root: Path, recs: dict) -> None:
    d = root / "src" / "onenumbersky"
    d.mkdir(parents=True)
    (d / "publish-log.json").write_text(json.dumps(recs), encoding="utf-8")
    (d / "publish.json").write_text(json.dumps({"videos": [
        {"id": k, "file": f"out/{k}.mp4", "note": "note " + k} for k in recs]}), encoding="utf-8")


def setup(tmp_path: Path):
    w = tmp_path / "发布"
    w.mkdir()
    (w / "publish_defaults.json").write_text('{"timezone": "Asia/Shanghai"}', encoding="utf-8")
    make_wanwu(w, "15_生日撞车", "2026-12-09 03:00", "生日撞车：23个人就够了｜生日悖论《生日撞车》数学说唱")
    make_wanwu(w, "16_换不换", "2026-12-10 03:00", "换不换：三门问题｜《换不换》")
    make_wanwu(w, "17_鸡兔同笼", "2026-12-11 03:00", "鸡兔同笼：一招抬腿法秒解｜孙子算经")
    (w / "04_掉头").mkdir()  # 没上传过，不算
    r = tmp_path / "Remotion"
    make_ons(r, {
        "A1": {"videoId": "v1", "title": "太阳光走8分钟", "requested": "public now (2026-12-02T21:53:12.256Z)",
               "status": {"publishAt": None}},
        "A3": {"videoId": "v3", "title": "On Venus, a day is longer than a year",
               "requested": "public at 2026-12-08T20:00:00+01:00", "status": {"publishAt": None}},
    })
    cfg = tmp_path / "distribute.yaml"
    cfg.write_text(f"""
timezone: Europe/Berlin
series:
  wanwu:
    name: 万物有歌
    source: {w}
    platforms:
      rednote: {{collection: 万物有歌, topics: [数学]}}
  onenumbersky:
    name: One Number Sky
    source: {r}
    platforms:
      rednote: {{collection: One Number Sky}}
schedules:
  rednote:
    time: 13:00
    rotation: [wanwu, onenumbersky]
""", encoding="utf-8")
    return load_config(cfg), w, r


def test_scan_sources(tmp_path):
    cfg, w, r = setup(tmp_path)
    ww = scan_wanwu(w, BERLIN)
    assert [v.key for v in ww] == ["wanwu/15_生日撞车", "wanwu/16_换不换", "wanwu/17_鸡兔同笼"]
    assert ww[0].youtube_at == datetime(2026, 12, 8, 20, 0)  # 北京 03:00 = 德国前一天 20:00
    ons = scan_onenumbersky(r, BERLIN)
    assert [v.key for v in ons] == ["onenumbersky/A1", "onenumbersky/A3"]
    assert ons[0].youtube_at == datetime(2026, 12, 2, 22, 53)
    assert ons[1].video == r / "out" / "A3.mp4"


def test_sync_drafts_and_flags(tmp_path):
    cfg, w, r = setup(tmp_path)
    items = {}
    added = sync(cfg, items, scan_wanwu(w, BERLIN) + scan_onenumbersky(r, BERLIN))
    assert len(added) == 5
    e = items["wanwu/17_鸡兔同笼"]["rednote"]
    assert e["title"] == "鸡兔同笼：一招抬腿法秒解" and e["status"] == PLANNED
    assert e["description"] == "第一段。" and e["topics"] == ["数学"]
    assert items["onenumbersky/A3"]["rednote"]["status"] == NEEDS_EDIT   # 英文标题超过 20 字
    # 人改过的文案，再同步不会被覆盖
    e["title"] = "我改的"
    assert sync(cfg, items, scan_wanwu(w, BERLIN)) == []
    assert items["wanwu/17_鸡兔同笼"]["rednote"]["title"] == "我改的"


def test_one_per_day_alternating_and_not_before_youtube(tmp_path):
    cfg, w, r = setup(tmp_path)
    items = {}
    sync(cfg, items, scan_wanwu(w, BERLIN) + scan_onenumbersky(r, BERLIN))
    got = assign_slots(cfg, items, "rednote", NOW)
    days = [(at.strftime("%m-%d %H:%M"), k) for k, at in got]
    assert days == [
        ("12-09 13:00", "wanwu/15_生日撞车"),
        ("12-10 13:00", "onenumbersky/A1"),
        ("12-11 13:00", "wanwu/16_换不换"),
        ("12-12 13:00", "onenumbersky/A3"),
        ("12-13 13:00", "wanwu/17_鸡兔同笼"),
    ]
    # 再排一次不会变
    assert assign_slots(cfg, items, "rednote", NOW) == []


def test_skip_and_one_series_runs_dry(tmp_path):
    cfg, w, r = setup(tmp_path)
    items = {}
    sync(cfg, items, scan_wanwu(w, BERLIN))
    items["wanwu/16_换不换"]["rednote"]["status"] = SKIP
    got = assign_slots(cfg, items, "rednote", NOW)
    # 只有万物有歌，就天天发万物有歌；17 要等 YouTube 公开（德国 12-10 20:00）之后
    assert [(k, at.strftime("%m-%d")) for k, at in got] == [("wanwu/15_生日撞车", "12-09"),
                                                            ("wanwu/17_鸡兔同笼", "12-11")]


def test_due_window_and_queue_roundtrip(tmp_path):
    cfg, w, r = setup(tmp_path)
    items = {}
    sync(cfg, items, scan_wanwu(w, BERLIN))
    assign_slots(cfg, items, "rednote", NOW)
    items["wanwu/15_生日撞车"]["rednote"]["status"] = DONE
    assert due(cfg, items, "rednote", NOW) == ["wanwu/16_换不换", "wanwu/17_鸡兔同笼"]
    save_queue(cfg.queue_path, items)
    assert load_queue(cfg.queue_path) == items


def test_example_config_loads():
    root = Path(__file__).resolve().parents[1]
    cfg = load_config(root / "examples" / "distribute.example.yaml")
    assert set(cfg.series) == {"wanwu", "onenumbersky"}
    assert cfg.schedules["rednote"].time.hour == 13
