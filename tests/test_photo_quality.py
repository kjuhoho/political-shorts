"""A wide photo pool is only as good as the order it is rotated in (live audit of the published videos,
2026-12-02): the good solo shots of the president were all 'used lately', so the rotation walked into the long
tail — a masked 2021 provincial governor under a 2026 cabinet meeting; a group photo was the only face of a
김민석 story and filled 10 of 19 cards; a founding father's oil portrait stood in for a Korean politician.
Quality ranks first, recency rotates inside a quality tier, and one photo never carries a whole video."""
import dataclasses

from political_shorts import asset_memory, images, people
from political_shorts.config import settings
from political_shorts.video import PER_PHOTO_MAX, _assign_images

LEE = [["이재명"], ["lee", "jae", "myung"], ["lee", "jae", "myung"]]
NOW = 2026
SINCE = images.PRESIDENT_SINCE


# ---- what the file name says --------------------------------------------------------------------------------

def test_a_named_portrait_is_the_best_photo():
    assert people.tier_of("Kim Min-seok's Portrait (2026.8.7).jpg", [["kim", "min", "seok"]], now_year=NOW) == 0


def test_named_and_alone_is_tier_one_and_a_group_or_event_is_tier_two():
    toks = [["kim", "min", "seok"]]
    assert people.tier_of("Prime Minister Kim Min-seok.jpg", toks, now_year=NOW) == 1
    assert people.tier_of("Kim Min-seok meets Indonesian Foreign Minister.png", toks, now_year=NOW) == 2
    assert people.tier_of("Lee Jae-myung photo with Democratic Party of Korea lawmakers-1.jpg", LEE,
                          now_year=NOW) == 2


def test_a_file_that_does_not_name_him_is_not_ranked_as_his_photo():
    # his category holds the other leader's photo too; that is not a picture of him
    assert people.tier_of("20251101 Sanae Takaichi at the APEC South Korea 2025 (15).jpg", LEE, now_year=NOW) == 2


def test_the_sitting_president_never_shows_the_governor_or_the_masked_candidate():
    for f in ("Governor of Gyeonggi Province Lee Jae-myung at the 2021 Basic Income Expo.jpg",
              "Lee Jae-myung wearing a protective mask (201013).jpg",
              "어버이날 행사…이재명 시장 부부 큰절 (1).jpg",
              "2015 G-RANK KOREA 시상식 (이재명 성남시장).jpg"):
        assert people.tier_of(f, LEE, since=SINCE, now_year=NOW) == 3, f


def test_a_photo_dated_before_the_inauguration_is_the_wrong_role_only_for_the_president():
    f = "Lee Jae myung January 2024 portrait 20240115.jpg"
    assert people.tier_of(f, LEE, since=SINCE, now_year=NOW) == 3
    assert people.tier_of(f, LEE, since=None, now_year=NOW) == 0      # for anyone else a 2024 shot is fine


def test_a_snapshot_from_decades_ago_is_a_last_resort_for_anyone():
    assert people.tier_of("Lee jae myung at 1976.jpg", LEE, now_year=NOW) == 3
    assert people.tier_of("Someone portrait 2018.jpg", [["someone"]], now_year=NOW) == 3
    assert people.tier_of("Someone portrait 2024.jpg", [["someone"]], now_year=NOW) == 0


def test_dates_are_read_in_the_forms_commons_files_use():
    assert people.photo_date("A 20251101 (15).jpg") == (2025, 11)
    assert people.photo_date("A (201013).jpg") == (2020, 10)
    assert people.photo_date("27.07.2026 - Cerimônia - 55424195853.jpg") == (2026, 7)
    assert people.photo_date("Kim Min-seok's Portrait (2024.7).png") == (2024, 7)
    assert people.photo_date("Lee at 1976.jpg") == (1976, 0)
    assert people.photo_date("Plain name.jpg") is None
    assert people.photo_date("IMG 55424195853.jpg") is None          # a long id is not a date


def test_ranking_puts_the_best_first_and_keeps_the_order_inside_a_tier():
    files = ["x meets y.jpg", "Kim Min-seok b.jpg", "Kim Min-seok portrait a.jpg", "Kim Min-seok c.jpg"]
    got = [f for f, _t in people.tiered(files, [["kim", "min", "seok"]], now_year=NOW)]
    assert got == ["Kim Min-seok portrait a.jpg", "Kim Min-seok b.jpg", "Kim Min-seok c.jpg", "x meets y.jpg"]


# ---- rotation inside the quality ranking --------------------------------------------------------------------

POOL = ["Kim Min-seok in April 2026.jpg", "Kim Min-seok's Portrait (2025.8).jpg", "Kim Min-seok 20250807.jpg",
        "Prime Minister Kim Min-seok.jpg", "WIPO Director General Meets Prime Minister of Republic of Korea.jpg",
        "Lee Jae-myung photo with Democratic Party of Korea lawmakers-1.jpg"]


def _env(monkeypatch, tmp_path, files=POOL, name_en="kim min seok"):
    lead = next(f for f in files if "portrait" in f.lower() or "April" in f)       # the article's own lead image
    cfg = dataclasses.replace(settings, data_dir=tmp_path, image_cache_dir=str(tmp_path / "c"))
    monkeypatch.setattr(images, "_resolve", lambda n, person=False: {
        "url": f"https://commons/{lead}", "width": 800, "title": images._pretty_file(lead), "file": lead,
        "article": "김민석_(정치인)"})
    monkeypatch.setattr(people, "photo_files", lambda n, c, article_title="", session=None: list(files))
    monkeypatch.setattr(people, "photo_tokens", lambda c, a, n: [["김민석"], name_en.split()])
    monkeypatch.setattr(people, "is_person", lambda *a, **k: True)
    monkeypatch.setattr(images, "_commons_info",
                        lambda f: {"url": f"https://commons/{f}", "width": 900, "height": 1200})
    return cfg


def _titles(got):
    return [g["title"] for g in got]


def test_a_group_photo_never_opens_a_video_while_a_solo_one_exists(monkeypatch, tmp_path):
    """Every solo photo used within the 12 days, one group photo never used: the old order opened on the group."""
    cfg = _env(monkeypatch, tmp_path)
    asset_memory.remember(cfg, [images._pretty_file(f) for f in POOL[:4]])
    got = images._portrait_infos("김민석", cfg, 3)
    assert not any("Democratic Party" in t or "WIPO" in t for t in _titles(got)), _titles(got)


def test_the_least_recently_used_good_photo_comes_first(monkeypatch, tmp_path):
    cfg = _env(monkeypatch, tmp_path)
    for i, f in enumerate(POOL[:4]):                       # oldest use first
        asset_memory.remember(cfg, [images._pretty_file(f)], now=1_000_000.0 + i)
    got = images._portrait_infos("김민석", cfg, 1)
    assert _titles(got) == [images._pretty_file(POOL[0])]


def test_the_governor_photos_are_left_out_for_the_president_while_good_ones_exist(monkeypatch, tmp_path):
    pool = ["Governor of Gyeonggi Province Lee Jae-myung at the Youth Radio Show.jpg",
            "Lee Jae-myung wearing a protective mask (201013).jpg",
            "Lee Jae-myung at 1976.jpg",
            "President Lee Jae-myung 2026 portrait.jpg", "Lee Jae-myung 20251210 portrait.jpg"]
    cfg = _env(monkeypatch, tmp_path, pool, "lee jae myung")
    got = images._portrait_infos("이재명", cfg, 3)
    assert len(got) == 2
    assert all("Governor" not in t and "mask" not in t and "1976" not in t for t in _titles(got)), _titles(got)


def test_with_fewer_than_two_good_photos_the_old_ones_are_better_than_none(monkeypatch, tmp_path):
    pool = ["President Lee Jae-myung 2026 portrait.jpg", "Lee Jae-myung at 1976.jpg"]
    cfg = _env(monkeypatch, tmp_path, pool, "lee jae myung")
    assert len(images._portrait_infos("이재명", cfg, 2)) == 2


def test_a_photo_the_name_did_not_date_is_still_caught_by_commons_metadata(monkeypatch, tmp_path):
    pool = ["Lee Jae-myung portrait a.jpg", "Lee Jae-myung portrait b.jpg", "Lee Jae-myung portrait c.jpg"]
    cfg = _env(monkeypatch, tmp_path, pool, "lee jae myung")
    monkeypatch.setattr(images, "_commons_info", lambda f: {
        "url": f"https://commons/{f}", "width": 900, "height": 1200,
        "taken": "2021-03-02 10:11:12" if " c." in f else "2026-01-05"})
    got = images._portrait_infos("이재명", cfg, 3)
    assert "Lee Jae-myung portrait c" not in _titles(got)
    assert len(got) == 2


def test_a_lookup_that_fails_once_is_tried_again(monkeypatch, tmp_path):
    cfg = _env(monkeypatch, tmp_path)
    calls = {}

    def flaky(f):
        calls[f] = calls.get(f, 0) + 1
        return None if calls[f] == 1 else {"url": f"https://commons/{f}", "width": 900, "height": 1200}

    monkeypatch.setattr(images, "_commons_info", flaky)
    assert len(images._portrait_infos("김민석", cfg, 3)) == 3


# ---- one photo never carries the whole video ----------------------------------------------------------------

def _segments(n):
    roles = ["hook", "summary", "summary", "what", "what", "what", "factcheck", "factcheck", "factcheck",
             "sides", "sides", "sides", "sides", "outro", "outro", "outro", "outro", "outro", "outro"]
    return [{"role": roles[i % len(roles)], "caption": f"c{i}", "narration": f"n{i}", "scene_type": ""}
            for i in range(n)]


def _media(portraits, others):
    imgs = [{"path": f"p{i}.jpg", "kind": "portrait", "query": "김민석", "is_lead": i == 0}
            for i in range(portraits)]
    imgs += [{"path": f"loc{i}.jpg", "kind": "photo", "query": f"장소{i}"} for i in range(others)]
    imgs += [{"path": f"v{i}.mp4", "kind": "video", "query": f"clip{i}"} for i in range(4)]
    return imgs


def test_one_collected_photo_fills_at_most_three_cards_of_a_19_card_video():
    out = _assign_images(_segments(19), _media(1, 12), topic="김민석")
    assert out.count("p0.jpg") <= PER_PHOTO_MAX
    assert out.count("p0.jpg") >= 1                           # it still opens the video
    assert out[0] == "p0.jpg"


def test_three_photos_may_fill_three_times_as_many_cards_but_never_more_than_half():
    out = _assign_images(_segments(19), _media(3, 12), topic="김민석")
    faces = [p for p in out if p and p.startswith("p")]
    assert len(faces) <= 3 * PER_PHOTO_MAX
    assert len(faces) <= round(19 * 0.5)
    assert all(out.count(f"p{i}.jpg") <= PER_PHOTO_MAX for i in range(3))


def test_with_nothing_else_to_show_a_face_still_beats_a_blank_backdrop():
    out = _assign_images(_segments(8), _media(1, 0)[:1], topic="김민석")
    assert all(p == "p0.jpg" for p in out)


def test_a_painted_likeness_is_not_a_photo_of_anyone():
    for f in ("John Jay (Gilbert Stuart portrait).jpg", "Portrait painting of a minister.jpg",
              "Lee caricature 2020.png", "이재명 초상화.jpg"):
        assert not people._usable(f), f
    assert people._usable("Kim Min-seok's Portrait (2025.8).jpg")


def test_a_shot_with_someone_else_is_a_group_shot_even_without_the_word_meets():
    toks = [["choo", "kyung", "ho"]]
    assert people.tier_of("Choo Kyung-ho & Valdis Dombrovskis - 2023.jpg", toks, now_year=NOW) == 2


def test_a_photo_too_small_to_download_is_not_picked_in_the_first_place(monkeypatch, tmp_path):
    """337x464 passed a 300px check and was then thrown away by the downloader (min 340): a person with 21 photos
    came out with one. The two checks must be the same, so the next candidate takes its place."""
    cfg = _env(monkeypatch, tmp_path)
    small = {"Kim Min-seok 20250807.jpg", "Prime Minister Kim Min-seok.jpg"}
    monkeypatch.setattr(images, "_commons_info", lambda f: {
        "url": f"https://commons/{f}", "width": 337 if f in small else 900, "height": 464 if f in small else 1200})
    got = images._portrait_infos("김민석", cfg, 3)
    assert len(got) == 3
    assert not any(t in {images._pretty_file(f) for f in small} for t in _titles(got)), _titles(got)
