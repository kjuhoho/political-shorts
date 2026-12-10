"""A post must never be lost to its own wording.

2026-12-08: four uploads in a row died with HTTP 400 "invalidDescription". YouTube refuses "<" and ">" in a
description, and the "추가 조사 자료" lines carry raw news headlines, one of which wrote its arrows as "->" and "=>".
A 400 is not retried, so each run ended `published=0 errors=…` and the evening slot stayed empty.
"""
import copy
import sys
import types

import pytest

from political_shorts.publishers.youtube import YouTubePublisher, minimal_snippet, rejected_field, youtube_safe

# the headline that took the four uploads down, as it stood in the description
REAL_LINE = ("- 이재명+트럼프 뉴욕발 ‘30분 회담’ 진실공방 -> 외교인가 조작인가 => ‘넥타이 색깔…: "
             "http://www.thedailymoney.com/news/articleView.html?idxno=1146208")


def test_arrows_written_with_angle_brackets_become_real_arrows():
    out = youtube_safe(REAL_LINE)
    assert "<" not in out and ">" not in out
    assert "진실공방 → 외교인가 조작인가 → ‘넥타이" in out
    assert out.endswith("idxno=1146208")  # the link itself is untouched


def test_any_other_angle_bracket_becomes_its_full_width_twin():
    assert youtube_safe("1 < 2 > 0 <br>") == "1 ＜ 2 ＞ 0 ＜br＞"
    assert youtube_safe("a <=> b <- c <= d") == "a ⇔ b ← c ← d"


def test_clean_text_is_unchanged_and_control_characters_go():
    plain = "조희대 탄핵안, 국회 본회의 보고…\n- 출처: https://example.com/a?b=1&c=2\n#정치 #shorts"
    assert youtube_safe(plain) == plain
    assert youtube_safe("a\x00b\x07c\x1fd") == "abcd"
    assert youtube_safe("") == "" and youtube_safe(None) == ""


def test_rejected_field_reads_the_reason_youtube_names():
    e = Exception('<HttpError 400 returned "The request metadata specifies an invalid video description.". '
                  "Details: \"[{'reason': 'invalidDescription'}]\">")
    assert rejected_field(e) == "description"
    assert rejected_field(Exception("reason: invalidTitle")) == "title"
    assert rejected_field(Exception("reason: invalidTags")) == "tags"
    assert rejected_field(Exception("quotaExceeded")) is None


def test_minimal_description_drops_links_and_stays_short():
    desc = "\n".join(["헤드라인", "소개"] + [f"- 출처 {i}: https://x.example/{i}" for i in range(30)]
                     + ["■ 고지", "이 영상은 공개 보도를 정리한 것입니다.", "가" * 1400, "마지막 줄"])
    snip = minimal_snippet({"title": "제목#shorts", "description": desc, "tags": ["a"]}, "description")
    assert "http" not in snip["description"]
    assert snip["description"].startswith("헤드라인\n소개\n■ 고지")
    assert len(snip["description"]) <= 1500
    assert snip["tags"] == ["a"] and snip["title"] == "제목#shorts"


def test_minimal_title_and_tags():
    plain = minimal_snippet({"title": "이재명 ‘회담’ ☃ 진실은?#shorts", "description": "d", "tags": ["a"]},
                            "title")["title"]
    assert "☃" not in plain and "‘" not in plain and plain.startswith("이재명 회담") and plain.endswith("진실은?#shorts")
    t = minimal_snippet({"title": "☃☃☃", "description": "d", "tags": ["a"]}, "title")["title"]
    assert t == "오늘의 정치 이슈#shorts"
    assert minimal_snippet({"title": "t", "description": "d", "tags": ["a", "b"]}, "tags")["tags"] == []


# -- the upload itself, against a fake Google client ----------------------------------------------------------
class _Rejected(Exception):
    pass


@pytest.fixture
def fake_google(monkeypatch, tmp_path):
    """Replaces googleapiclient. `reject(body)` returns an error text to make the insert fail, or None."""
    calls = {"bodies": [], "thumbs": 0}
    state = {"reject": lambda body: None}

    class Req:
        def __init__(self, body):
            self.body = body

        def next_chunk(self):
            calls["bodies"].append(copy.deepcopy(self.body))  # the publisher edits its body in place on a retry
            why = state["reject"](self.body)
            if why:
                raise _Rejected(why)
            return None, {"id": "VID123"}

    class Videos:
        def insert(self, part, body, media_body):
            return Req(body)

    class Thumbs:
        def set(self, videoId, media_body):
            calls["thumbs"] += 1
            return types.SimpleNamespace(execute=lambda: {})

    class Service:
        def videos(self):
            return Videos()

        def thumbnails(self):
            return Thumbs()

    discovery = types.ModuleType("googleapiclient.discovery")
    discovery.build = lambda *a, **k: Service()
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda *a, **k: object()
    pkg = types.ModuleType("googleapiclient")
    pkg.discovery, pkg.http = discovery, http
    for name, mod in (("googleapiclient", pkg), ("googleapiclient.discovery", discovery),
                      ("googleapiclient.http", http)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(YouTubePublisher, "_credentials", lambda self: object())
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    return types.SimpleNamespace(calls=calls, state=state, video=video)


def _meta(**kw):
    meta = {"title": "조희대 탄핵안, 이르면 내일 표결?#shorts",
            "description": "헤드라인\n\n■ 추가 조사 자료\n" + REAL_LINE + "\n\n#정치 #shorts",
            "tags": ["정치", "탄핵 -> 표결", " "], "privacy_status": "public"}
    meta.update(kw)
    return meta


def test_upload_sends_a_description_without_angle_brackets(fake_google):
    res = YouTubePublisher()._do_publish(fake_google.video, _meta())
    assert res.status == "ok" and res.remote_id == "VID123"
    (body,) = fake_google.calls["bodies"]          # accepted first time: exactly one upload
    sn = body["snippet"]
    assert "<" not in sn["description"] and ">" not in sn["description"]
    assert "→ 외교인가" in sn["description"]
    assert sn["tags"] == ["정치", "탄핵 → 표결"]    # blank tag dropped, arrows fixed there too


def test_title_is_made_safe_too(fake_google):
    YouTubePublisher()._do_publish(fake_google.video, _meta(title="여 -> 야, 공방 <속보>#shorts"))
    t = fake_google.calls["bodies"][0]["snippet"]["title"]
    assert "<" not in t and ">" not in t and t.startswith("여 → 야, 공방 ＜속보＞")


def test_a_refused_description_is_resent_once_in_a_minimal_form(fake_google):
    # YouTube still finds something wrong with the link lines: the post goes out without them
    fake_google.state["reject"] = lambda b: (
        'HttpError 400 "invalid video description" reason: invalidDescription'
        if "http" in b["snippet"]["description"] else None)
    res = YouTubePublisher()._do_publish(fake_google.video, _meta())
    assert res.status == "ok" and res.remote_id == "VID123"
    first, second = fake_google.calls["bodies"]
    assert "http" in first["snippet"]["description"] and "http" not in second["snippet"]["description"]
    assert second["snippet"]["description"].startswith("헤드라인")


def test_a_second_refusal_is_not_retried_forever(fake_google):
    fake_google.state["reject"] = lambda b: "reason: invalidDescription"
    with pytest.raises(_Rejected):
        YouTubePublisher()._do_publish(fake_google.video, _meta())
    assert len(fake_google.calls["bodies"]) == 2     # the first try and one minimal retry, nothing more


def test_unrelated_errors_still_surface_without_a_second_upload(fake_google):
    fake_google.state["reject"] = lambda b: "quotaExceeded: The request cannot be completed"
    with pytest.raises(_Rejected):
        YouTubePublisher()._do_publish(fake_google.video, _meta())
    assert len(fake_google.calls["bodies"]) == 1
