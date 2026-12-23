"""A story about the Korean courts must never show another country's court.

Found 2026-12-23 (the month's biggest story is the Chief Justice's impeachment): ko.wikipedia's bare "대법원" is a
concept article whose lead photo is the US Supreme Court building, bare "헌법재판소" leads with the inside of
Taiwan's Judicial Yuan — and the picture list of 8+ videos in the previous two weeks carried exactly those two
titles. The Korean articles lead with a logo, so the building shots are listed by hand (looked at, one by one)."""
import dataclasses

from political_shorts import asset_memory, images
from political_shorts.config import settings
from political_shorts.people import is_person as REAL_IS_PERSON   # conftest stubs people.is_person per test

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


# ---- a court is never "a person" ----------------------------------------------------------------------------
# Found by running the real collector on '대법관 후보 제청 둘러싼 대법원 대통령실 공방': '대법원' sits before the role
# word '대통령(실)', so it was taken for somebody's name; Wikidata's concept item of a supreme court has no
# "instance of", so the fail-open check let it through, and the portrait step returned the US Supreme Court
# building, a Bangladesh court and a Mississippi justice's face as "portraits" of a Korean court story.

def test_an_institution_next_to_a_role_word_is_not_a_name():
    from political_shorts.hook import candidate_people
    assert "대법원" not in candidate_people("대법관 후보 제청 둘러싼 대법원 대통령실 공방")
    assert "헌법재판소" not in candidate_people("헌법재판소 재판관 임명 두고 여야 충돌")
    assert candidate_people("강훈식 비서실장 사의 표명") == ["강훈식"]          # real names still come through


class _Reply:
    def __init__(self, payload):
        self.status_code, self._p = 200, payload

    def json(self):
        return self._p


def _wikidata_session(claims):
    class S:
        def get(self, url, params=None, timeout=0):
            if "wikipedia.org" in url:
                return _Reply({"query": {"pages": {"1": {"pageprops": {"wikibase_item": "Q1"}}}}})
            return _Reply({"entities": {"Q1": {"claims": claims}}})
    return S()


def _claim(qid):
    return [{"mainsnak": {"datavalue": {"value": {"id": qid}}}}]


def test_a_concept_item_with_only_subclass_of_is_not_a_person(tmp_path):
    cfg = _cfg(tmp_path)
    assert REAL_IS_PERSON("최고 법원", cfg, _wikidata_session({"P279": _claim("Q41487")})) is False


def test_the_other_wikidata_answers_are_unchanged(tmp_path):
    cfg = _cfg(tmp_path)
    assert REAL_IS_PERSON("가", cfg, _wikidata_session({"P31": _claim("Q5")})) is True            # a human
    assert REAL_IS_PERSON("나", cfg, _wikidata_session({"P31": _claim("Q6256")})) is False        # a country
    assert REAL_IS_PERSON("다", cfg, _wikidata_session({})) is True                               # unknown: fail open


def test_a_court_headline_asks_for_no_portrait_of_the_court(monkeypatch, tmp_path):
    from political_shorts.hook import Frame, detect_entities
    _fake_commons(monkeypatch, strict=False)
    asked = []
    monkeypatch.setattr(images, "_portrait_infos", lambda name, cfg, n=1: asked.append(name) or [])
    cfg = dataclasses.replace(settings, data_dir=tmp_path, image_cache_dir=str(tmp_path / "img"))
    headline = "대법관 후보 제청 둘러싼 대법원 대통령실 공방"
    images.collect_images(detect_entities(headline), Frame("clash"), headline, cfg, want=4)
    assert not (set(asked) & BARE)
