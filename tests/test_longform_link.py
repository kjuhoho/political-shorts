"""2026-12-10 (owner): shorts viewers should flow to the longform on their own. A short's description opens with a link to the
channel's latest longform; the longform's upload receipts are the only thing it reads."""
import json
from datetime import date
from pathlib import Path

from political_shorts.longform_link import WINDOW_DAYS, link_lines, recent_longforms

TODAY = date(2026, 12, 11)


def receipt(folder: Path, day: str, **fields):
    row = dict(status="uploaded", episode=f"longform-{day}", url=f"https://www.youtube.com/watch?v={day}", **fields)
    (folder / f"longform-{day}.json").write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def test_the_newest_recent_uploads_come_first_and_old_or_unfinished_ones_are_left_out(tmp_path):
    receipt(tmp_path, "2026-12-11", format="brief")
    receipt(tmp_path, "2026-12-09", format="viewpoints", topic="조희대 탄핵소추안")
    receipt(tmp_path, "2026-12-01", format="brief")                                        # too old
    (tmp_path / "longform-2026-12-10.json").write_text(json.dumps(dict(status="reserved", url="x")), encoding="utf-8")
    (tmp_path / "longform-2026-12-08.json").write_text("not json", encoding="utf-8")
    (tmp_path / "retry-2026-12-10.json").write_text("{}", encoding="utf-8")                # an attempt reservation, not an upload
    found = recent_longforms(tmp_path, TODAY)
    assert [v["day"].isoformat() for v in found] == ["2026-12-11", "2026-12-09"]
    assert found[1]["format"] == "viewpoints" and found[1]["topic"] == "조희대 탄핵소추안"
    assert WINDOW_DAYS == 3


def test_a_receipt_from_before_the_format_existed_counts_as_the_briefing(tmp_path):
    receipt(tmp_path, "2026-12-10")
    assert recent_longforms(tmp_path, TODAY)[0]["format"] == "brief"


def test_a_short_about_the_same_event_gets_the_two_readings_video_of_that_event(tmp_path):
    receipt(tmp_path, "2026-12-10", format="viewpoints", topic="한준호 청문회 중수청 이해충돌 공정성 논란")
    receipt(tmp_path, "2026-12-11", format="brief")
    lines = link_lines("한준호, 중수청 수사 이해충돌 우려에 “공정성 의심되면 직무 회피”", TODAY, tmp_path)
    assert lines == ["▶ 이 사건을 진보·보수 매체의 시각으로 나눠 본 5분 영상", "https://www.youtube.com/watch?v=2026-12-10"]


def test_a_short_about_another_event_gets_the_latest_two_readings_video(tmp_path):
    receipt(tmp_path, "2026-12-10", format="viewpoints", topic="한준호 청문회 중수청 이해충돌 공정성 논란")
    receipt(tmp_path, "2026-12-11", format="brief")
    lines = link_lines("기준금리 동결, 한국은행 금통위 결정", TODAY, tmp_path)
    assert lines[0].startswith("▶ 같은 사건, 진보·보수 매체는 어떻게 다르게 볼까?")
    assert lines[1].endswith("2026-12-10")


def test_without_a_two_readings_video_the_latest_briefing_is_linked(tmp_path):
    receipt(tmp_path, "2026-12-10", format="brief")
    receipt(tmp_path, "2026-12-11", format="brief")
    assert link_lines("아무 주제", TODAY, tmp_path) == ["▶ 오늘의 정치 5분 영상", "https://www.youtube.com/watch?v=2026-12-11"]


def test_a_particle_does_not_hide_that_it_is_the_same_event(tmp_path):
    receipt(tmp_path, "2026-12-10", format="viewpoints", topic="조희대 대법원장 탄핵소추안 본회의 보고")
    lines = link_lines("조희대의 탄핵소추안이 본회의에 올랐다", TODAY, tmp_path)
    assert lines[0].startswith("▶ 이 사건을")


def test_no_recent_longform_or_no_folder_means_no_lines_and_never_an_error(tmp_path):
    assert link_lines("주제", TODAY, tmp_path) == []
    assert link_lines("주제", TODAY, tmp_path / "missing") == []
    receipt(tmp_path, "2026-11-01", format="brief")
    assert link_lines("주제", TODAY, tmp_path) == []
    assert link_lines(None, TODAY, tmp_path) == []                                          # even a broken caller


def test_the_receipt_folder_is_the_one_the_longform_uploader_writes():
    from political_shorts.longform_link import RECEIPTS
    root = Path(__file__).resolve().parents[1]
    assert RECEIPTS == root / "longform_system" / "state" / "uploads"


def test_a_short_description_opens_with_the_link_when_a_longform_exists(tmp_path, monkeypatch):
    from political_shorts import longform_link, metadata
    receipt(tmp_path, "2026-12-11", format="brief")
    monkeypatch.setattr(longform_link, "RECEIPTS", tmp_path)
    monkeypatch.setattr(metadata, "longform_link_lines",
                        lambda headline, today: longform_link.link_lines(headline, TODAY, tmp_path))
    script = {"headline": "테스트 이슈", "segments": [], "sources": [], "images": [], "disclaimer": "고지", "entities": {}}
    description = metadata.build_metadata(script, {"passed": True, "warnings": []}, Path("x.mp4"))["description"]
    first = description.split("\n")
    assert first[0] == "테스트 이슈"
    assert "▶ 오늘의 정치 5분 영상" in first[:6]
    assert "https://www.youtube.com/watch?v=2026-12-11" in first[:6]


def test_a_short_description_is_unchanged_when_there_is_no_longform(tmp_path, monkeypatch):
    from political_shorts import metadata
    monkeypatch.setattr(metadata, "longform_link_lines", lambda headline, today: [])
    script = {"headline": "테스트 이슈", "segments": [], "sources": [], "images": [], "disclaimer": "고지", "entities": {}}
    description = metadata.build_metadata(script, {"passed": True, "warnings": []}, Path("x.mp4"))["description"]
    assert "▶ 오늘의 정치 5분 영상" not in description and "youtube.com/watch" not in description
