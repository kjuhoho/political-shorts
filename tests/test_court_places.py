"""A story about the Korean courts must never show another country's court.

Found 2026-12-23 (the month's biggest story is the Chief Justice's impeachment): ko.wikipedia's bare "대법원" is a
concept article whose lead photo is the US Supreme Court building, bare "헌법재판소" leads with the inside of
Taiwan's Judicial Yuan — and the picture list of 8+ videos in the previous two weeks carried exactly those two
titles. The Korean articles lead with a logo, so the building shots are listed by hand (looked at, one by one)."""
import dataclasses

from political_shorts import asset_memory, images
from political_shorts.config import settings

BARE = {"대법원", "헌법재판소", "법원", "헌재", "최고 법원"}


def _all_location_titles() -> set[str]:
    titles = set(images.LOCATION_POOL) | set(images.MINISTRY_LOCATION.values()) | set(images.REGION_LOCATION.values())
    for group in (images._TOPIC_LOCATION, images._FRAME_LOCATION):
        for v in group.values():
            titles |= set(v)
    return titles


def test_no_location_title_is_a_bare_court_concept_article():
    assert not (_all_location_titles() & BARE)


def test_court_words_in_a_headline_point_at_the_korean_courts():
    m = images.MINISTRY_LOCATION
    assert m["대법원"] == m["법원"] == "대한민국 대법원"
    assert m["헌법재판소"] == m["헌재"] == "대한민국 헌법재판소"
    assert {"대한민국 대법원", "대한민국 헌법재판소"} <= set(images.VERIFIED_PLACE_FILES)
    assert images._FRAME_LOCATION["scandal"][:2] == ["대한민국 대법원", "대한민국 헌법재판소"]


def _fake_commons(monkeypatch, sizes=None, strict=True):
    sizes = sizes or {}
    seen_calls = []

    def fake(filename):
        seen_calls.append(filename)
        w, h = sizes.get(filename, (1600, 1100))
        return {"url": f"https://upload.example/{filename}", "author": "a", "license": "CC BY 4.0",
                "source_url": "https://commons.example/" + filename, "width": w, "height": h, "taken": ""}

    monkeypatch.setattr(images, "_commons_info_retry", fake)
    if strict:        # the generic Wikipedia path must not be touched for these two places
        monkeypatch.setattr(images, "_resolve",
                            lambda *a, **k: (_ for _ in ()).throw(AssertionError("_resolve used")))
    else:             # whole-path test: nobody has a portrait, the generic places resolve to nothing
        monkeypatch.setattr(images, "_resolve", lambda *a, **k: None)
        monkeypatch.setattr(images, "_wikidata_portrait", lambda *a, **k: None)
    return seen_calls


def _cfg(tmp_path):
    return dataclasses.replace(settings, data_dir=tmp_path)


def test_the_supreme_court_is_its_own_building_never_resolved_through_wikipedia(monkeypatch, tmp_path):
    _fake_commons(monkeypatch)
    out = images._location_infos("대한민국 대법원", _cfg(tmp_path), 1)
    assert [o["file"] for o in out] == ["Supreme Court of Korea (2020).jpg"]
    assert out[0]["title"] == "Supreme Court of Korea (2020)"
    assert "United States" not in out[0]["title"]


def test_the_constitutional_court_rotates_through_its_three_building_shots(monkeypatch, tmp_path):
    _fake_commons(monkeypatch)
    cfg = _cfg(tmp_path)
    files = images.VERIFIED_PLACE_FILES["대한민국 헌법재판소"]
    # the one used most recently goes to the back
    monkeypatch.setattr(asset_memory, "recent",
                        lambda c: {images._pretty_file(files[0]), images._pretty_file(files[1])})
    first = images._location_infos("대한민국 헌법재판소", cfg, 1)
    assert [o["file"] for o in first] == [files[2]]
    three = images._location_infos("대한민국 헌법재판소", cfg, 3)
    assert [o["file"] for o in three] == [files[2], files[0], files[1]]


def test_a_shot_that_is_too_small_or_missing_is_skipped(monkeypatch, tmp_path):
    files = images.VERIFIED_PLACE_FILES["대한민국 헌법재판소"]
    _fake_commons(monkeypatch, sizes={files[0]: (200, 150)})
    got = images._location_infos("대한민국 헌법재판소", _cfg(tmp_path), 3)
    assert [o["file"] for o in got] == files[1:]
    monkeypatch.setattr(images, "_commons_info_retry", lambda f: None)         # Commons down: no picture, no crash
    assert images._location_infos("대한민국 대법원", _cfg(tmp_path), 1) == []


def test_every_hand_listed_file_is_a_plain_building_shot_by_name():
    for files in images.VERIFIED_PLACE_FILES.values():
        for f in files:
            assert f.lower().endswith((".jpg", ".png"))
            assert not any(w in f.lower() for w in ("portrait", "justice", "plaque", "birthplace", "meeting"))


def test_a_court_story_gets_the_korean_courts_in_its_picture_list(monkeypatch, tmp_path):
    """Whole path: a headline naming the Supreme Court asks for the Korean court first, and what comes back is
    the Korean building."""
    from political_shorts.hook import Frame, detect_entities

    _fake_commons(monkeypatch, strict=False)
    cfg = dataclasses.replace(settings, data_dir=tmp_path, image_cache_dir=str(tmp_path / "img"))
    monkeypatch.setattr(images, "_make_asset",
                        lambda info, query, kind, cache_dir: type("A", (), {
                            "query": query, "url": info["url"], "title": info["title"], "kind": kind,
                            "is_lead": False})())
    headline = "조희대 대법원장 탄핵소추안 가결…대법원은 권한대행 체제로"
    ent = detect_entities(headline)
    assets = images.collect_images(ent, Frame("scandal"), headline, cfg, want=4)
    queries = [a.query for a in assets]
    assert "대한민국 대법원" in queries
    assert not (set(queries) & BARE)
    court = next(a for a in assets if a.query == "대한민국 대법원")
    assert court.title == "Supreme Court of Korea (2020)"
