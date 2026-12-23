"""A location card must show the place, not somebody doing something there.

Found by watching three videos the pipeline built (CI dry run, 2026-12-23): under a story about one politician the
location cards carried "Shigeru Ishiba greeting Lee Jae-Myung", "President Trump addresses the South Korean National
Assembly", an Indian minister's wreath-laying, a firefighter with a microphone, a K-pop fan-sign. They came from the
Commons gallery of a place (images._place_files); neutral_shots had Korean role words but could not see English ones.
Every file name below was in a real picture list."""
import pytest

from political_shorts import images

# (file name as Commons lists it, place it was filed under)
PEOPLE_OR_EVENTS = [
    "Shigeru Ishiba greeting Lee Jae-Myung.jpg",
    "President Trump addresses the South Korean National Assembly 2017.jpg",
    "The Defence Minister, Shri A. K. Antony and the delegation members observe silence after laying a wreath at "
    "the National Cemetery, in Seoul on September 03, 2010.jpg",
    "2004년 11월 3일 서울특별시 서초구 터널배연차량 시연회 DSC 0027.jpg",
    "Apink - KOREA 360 1st Anniversary Celebration ON THE K 360 (1).jpg",
    "250913 HDEX 팬사인회 (三浦孝太).jpg",
    "230423 올해도 글렀나봄 (미노이).jpg",
    "2014 Worlds Finals - 09.jpg",
    "Governor Dong Yeon Kim, Alexandria.jpg",
    "Seoul vs. Jeonbuk.jpg",
    "광주 평화의 소녀상.jpg",
    "Megawati Sukarnoputri visit to Cheongwadae 2017 (12).jpg",
]

PLACES = [
    "Gwanghwamun Square 2026.jpg",
    "Nightview of the Gwanghwamun Square 2024.jpg",
    "National Assembly Building of the Republic of Korea.jpg",
    "Sculpture of National Assembly Building.jpg",
    "Seoul City Hall 20190608 001.jpg",
    "Yeouido2025.jpg",
    "Ministry of Oceans and Fisheries(South Korea).jpg",
    "Presidential Office Yongsan (2022).jpg",
    "Dongdaemun Design Plaza grass.jpg",
    "Busan Port in 2018.jpg",
    "Gangwon Provincial Office in Chuncheon (4).jpg",
    "20250511 국회의사당역 역명판.jpg",
    "제주도청 제1청사 본관 (3).jpg",
    "Korea GwangjangMarket Eats 03 (13885175863).jpg",
    "Namdaemun market(2).jpg",
    "Port of Pyeongtaek-Dangjin (South Korea) 평택당진항.jpg",
    "Court building of Constitutional Court of Korea.jpg",
]


@pytest.mark.parametrize("name", PEOPLE_OR_EVENTS)
def test_a_photo_of_people_or_an_event_is_never_location_filler(name):
    assert images.neutral_shots([name, "Yeouido2025.jpg"], "여의도") == ["Yeouido2025.jpg"]


@pytest.mark.parametrize("name", PLACES)
def test_a_photo_of_the_place_itself_is_kept(name):
    assert images.neutral_shots([name], "") == [name]


def test_the_place_cache_was_versioned_so_old_unfiltered_lists_are_not_reused():
    assert images.PLACE_CACHE_VER >= "v9"


# ---- two older holes found in the same audit ---------------------------------------------------------------------

def test_a_modern_dated_file_is_not_mistaken_for_a_historic_one():
    """'20190608' contains '1906': the old check threw away every photo dated 2018-2019 as if it were 1906."""
    assert images.neutral_shots(["Seoul City Hall 20190608 001.jpg", "Cheonggye 20180311.jpg"]) \
        == ["Seoul City Hall 20190608 001.jpg", "Cheonggye 20180311.jpg"]
    for old in ("Aerial view of Gwanghwamun, 1965.jpg", "Gwanghwamun 19650101.jpg", "Seoul 1894.jpg"):
        assert images.neutral_shots([old]) == [], old


def test_the_national_assembly_in_korean_is_not_a_meeting():
    """국[회의]사당 contains the word 회의 (meeting), so every Korean-named Assembly photo was dropped."""
    assert images.neutral_shots(["국회의사당 전경 2020.jpg"]) == ["국회의사당 전경 2020.jpg"]
    assert images.neutral_shots(["국회의사당 앞 집회.jpg", "국회 본회의 회의 장면.jpg"]) == []
