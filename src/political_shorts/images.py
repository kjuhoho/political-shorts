"""Keyless, free image collection — Korean Wikipedia + Wikimedia Commons.

Sources, all deterministic and safe for an unattended public channel:
  * a rotating pool of Korea-politics LOCATIONS with real photos (National
    Assembly building, Yeouido skyline, Gwanghwamun Square, Yeouido park) — no
    identifiable individual is the subject, always relevant, never wrong.
  * a PORTRAIT of each politician named in the headline, taken from the lead
    image of their Korean Wikipedia article — but only when that article is a
    normal biography (``type == "standard"``) with a raster photo. Ambiguous
    names (disambiguation pages, e.g. 김용범) and missing articles resolve to
    nothing, so a face is never guessed.

Together a typical video gets 4-6 *different* real photos, one per card.
Cards left without a photo fall back to the drawn iconographic backdrop.
No API keys, no signup, no cost.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote

import requests

from .config import Settings, settings
from .hook import Entities, Frame, candidate_people, detect_topic, pick_actor
from . import asset_memory, people
from .logging_setup import get_logger
from .textutil import clean_text

log = get_logger("images")

UA = ("political-shorts/1.0 "
      "(https://github.com/kjuhoho/political-shorts; sunlikebe@gmail.com)")
TIMEOUT = 15
MIN_W, MIN_H = 340, 340
MAX_BYTES = 14_000_000

PRESIDENT_NAME = "이재명"          # sitting president — bio page is a standard article
PRESIDENT_SINCE = (2025, 6)        # inaugurated June 2025: a photo of him from before is a different role
                                  # (a masked provincial governor under a cabinet meeting, 2026-12-01)
MAX_IMAGES = 20                   # hard ceiling: beyond this the download time stops being worth it
PHOTOS_PER_PERSON = 3              # different shots of the SAME person in one video — with one, the subject's
                                  # single face had to carry the whole story (user, 2026-10-06)
PLACE_CACHE_VER = "v9"             # v9: English role/event words and fan-cams filtered (2026-12-23)
PLACE_SHOTS = 12                   # pictures kept per place: past this an article's gallery is mostly noise
# A place's article also carries pictures that are not neutral filler for an unrelated story: a square's
# article illustrates the rally that happened there. Those stay out.
_NOT_NEUTRAL = ("protest", "rally", "demonstration", "집회", "시위", "촛불", "candle", "탄핵", "추모", "추모제",
                "funeral", "장례", "분향", "crash", "사고", "disaster", "참사", "fire", "화재", "war", "전쟁",
                "victim", "희생", "memorial", "위안부", "comfort women",
                # a venue's article is mostly the EVENTS held there: an AFC Champions League photo opened a
                # video about a constitutional amendment (caught live, 2026-10-06). Note the words have to be
                # distinctive — a bare "경기" would throw away 경기도청.
                "afc", "fifa", "league", "champions", "match", "concert", "콘서트", "festival", "축제",
                "olympic", "올림픽", "marathon", "k-pop", "kpop", "idol", " vs ", "cup",
                # the rest of the tail, seen live: drills, building sites, and one official's own meeting
                "소방", "훈련", "구급", "구조", "건설현장", "공사", "meets", "meeting", "접견", "면담",
                "ambassador", "대사", "간담회", "기자회견", "ceremony", "기공식", "착공",
                # a ROLE in the file name means the picture is of someone doing something, not of the place.
                # (hook.candidate_people cannot judge a file name: it reads '경기도' and '남대문' as people.)
                # '시장' is deliberately absent - it is also every market in the pool.
                "지사", "장관", "의원", "대통령", "총리", "청장", "위원장", "군수", "후보", "비서실장",
                "대변인", "총장", "방문", "참석", "회의", "연설", "격려",
                # live audit of three built videos, 2026-12-23: the same kind of file in Korean — a fire
                # department's smoke-vehicle demo, a fan-sign, an award night, the peace statue
                "시연", "공연", "사인회", "싸인회", "팬미팅", "시상식", "출정식", "취임", "소녀상", "사건")
# ...and in ENGLISH, which the Korean words above cannot see. Commons names half its files in English, and a
# card about one politician showed "Shigeru Ishiba greeting Lee Jae-Myung", "President Trump addresses the South
# Korean National Assembly" and an Indian minister's wreath-laying (all 2026-12-23). Whole words only, so
# "Presidential Office" and "Ministry of Oceans and Fisheries" are still the buildings they are.
_NOT_NEUTRAL_EN = re.compile(
    r"\b(?:president|prime minister|minister(?!'s)|governor|mayor|speaker|secretary|ambassador|delegation|"
    r"visit|visits|visited|"
    r"greeting|greets|addresses|speech|wreath|summit|talks|handshake|interview|fan ?sign|fan ?meeting|"
    r"finals|worlds|anniversary|celebration|performance|inauguration|incident|conference|seminar|forum|expo|"
    r"exhibition|showcase|awards?|business review|vs\.?)\b|\bces 20\d\d", re.IGNORECASE)
# a year in the 1800s/1900s — but as a whole number or the head of a YYYYMMDD date: "20190608" holds "1906" and was
# thrown out as a 1906 photo
_OLD_YEAR = re.compile(r"(?<!\d)1[89]\d\d(?:\d{4})?(?!\d)")
# a fan-cam is named "YYMMDD <event> (<stage name>)": a six-digit date up front, a person in brackets at the end
_FANCAM = re.compile(r"^\d{6} .*\([가-힣\u3040-\u30ff\u4e00-\u9fff]{2,6}\)(?:\.\w+)?$")
MAX_PORTRAITS = 8                  # people faces per video (user wants portraits to
                                  # dominate; locations are only filler / safe
                                  # backdrops for cards about no one in particular)

# The two courts of the month. ko.wikipedia's bare "대법원" is a concept article whose lead photo is the US
# Supreme Court building, bare "헌법재판소" leads with the inside of Taiwan's Judicial Yuan, and the Korean
# articles ("대한민국 대법원", "대한민국 헌법재판소") lead with a logo, so no title resolves to the right
# building by itself. Found 2026-12-23: 8+ videos of the previous two weeks carried "대법원" / "헌법재판소" in their
# picture list. These shots were looked at one by one (building only, nobody who matters in front of it); the
# Commons category of either court also holds portraits, plaques and conferences, so it is not swept.
VERIFIED_PLACE_FILES = {
    "대한민국 대법원": ["Supreme Court of Korea (2020).jpg"],
    "대한민국 헌법재판소": ["Constitutional Court of Korea (2015).jpg",
                     "Court building of Constitutional Court of Korea.jpg", "헌법재판소 001.jpg"],
}

# verified: each Korean-Wikipedia page has a raster lead photo on Commons and no
# single identifiable person as its subject. Shuffled per story (see
# collect_images) so consecutive videos don't reuse the same 4 shots.
# NOTE: bare "대법원"/"헌법재판소" resolve to the *US Supreme Court* / *Taiwan
# Judicial Yuan* lead image on ko.wikipedia (generic concept articles), so they
# are deliberately NOT here. Only titles whose ko-wiki lead image is a real
# Korean raster photo belong in this pool.
# Every title here resolves to a real raster lead image on ko.wikipedia — checked live, title by title
# (2026-09 for the first block, 2026-10-01 for the rest). A title that stops resolving simply falls through to
# the next one, so a broken entry costs nothing but a slot.
LOCATION_POOL = [
    "대한민국 국회의사당", "국회의사당역", "여의도", "여의도공원",
    "광화문광장", "서울광장", "청계천", "청계광장",
    "서울특별시청", "경복궁", "경복궁 광화문", "숭례문", "흥인지문", "덕수궁", "창덕궁",
    "국립중앙박물관", "국립중앙도서관", "국립서울현충원", "북악산",
    "한강", "서울역", "남산서울타워", "63빌딩", "코엑스", "용산구", "여의도동",
    "세종특별자치시", "인천국제공항", "김포국제공항", "서울월드컵경기장",
    # 2026-10-06: the pool was 30 titles for two videos a day, so asset_memory had nothing left to rotate to
    # by midweek. Each of these was resolved live and its lead photo CHECKED to be its own subject — the
    # batch's rejects are instructive: "수원시청" leads with a fortress gate, "국립과천과학관" with a train,
    # "강남역"/"홍대입구역" with platform signage (this project has shipped station signage over a story about
    # Pyongyang), "서대문형무소역사관" with a prison (too charged for filler on an unrelated story).
    "문화체육관광부", "농림축산식품부", "해양수산부", "산업통상자원부",
    "부산광역시청", "대구광역시청", "광주광역시청", "제주특별자치도청", "경기도청", "울산광역시청",
    "성남시청", "고양시청", "세종특별자치시청", "전북특별자치도청", "강원특별자치도청", "경상북도청",
    "명동", "광장시장", "남대문시장", "동대문디자인플라자", "롯데월드타워",
    "인천항", "부산항", "평택항",
]
# frame-relevant establishing shots, tried before the shuffled general pool. Several per frame on purpose:
# with one or two, the same building opened four videos out of five (live audit 2026-09-30), and
# asset_memory can only rotate what the list actually offers.
_FRAME_LOCATION = {
    "scandal": ["대한민국 대법원", "대한민국 헌법재판소", "법무부 (대한민국)", "대한민국 경찰청",
                "광화문광장", "대한민국 국회의사당", "서울광장"],
    "vote": ["대한민국 국회의사당", "국회의사당역", "여의도동", "서울광장"],
    "clash": ["대한민국 국회의사당", "광화문광장", "서울특별시청", "여의도", "청계광장"],
    "personnel": ["대한민국 국회의사당", "서울특별시청", "세종특별자치시", "용산구", "세종특별자치시청"],
    "poll": ["서울광장", "광화문광장", "청계광장", "서울역", "명동", "광장시장"],
    "remark": ["대한민국 국회의사당", "광화문광장", "용산구", "여의도"],
    "appoint": ["대한민국 국회의사당", "세종특별자치시", "용산구"],
    "economy": ["한국은행", "기획재정부", "국세청 (대한민국)", "코엑스",
                "남대문시장", "광장시장", "산업통상자원부", "부산항", "인천항"],
    "security": ["판문점", "임진각", "도라산역", "오두산 통일전망대"],
}
# ministry / agency shots for stories that name one — tried before the frame pool when the headline matches
MINISTRY_LOCATION = {
    "기획재정부": "기획재정부", "기재부": "기획재정부", "외교부": "외교부 (대한민국)",
    "행정안전부": "행정안전부", "행안부": "행정안전부", "복지부": "보건복지부 (대한민국)",
    "보건복지부": "보건복지부 (대한민국)", "고용노동부": "고용노동부", "노동부": "고용노동부",
    "국토교통부": "국토교통부", "국토부": "국토교통부", "교육부": "교육부 (대한민국)",
    "법무부": "법무부 (대한민국)", "경찰": "대한민국 경찰청", "경찰청": "대한민국 경찰청",
    "한국은행": "한국은행", "국세청": "국세청 (대한민국)", "대법원": "대한민국 대법원", "법원": "대한민국 대법원",
    "헌법재판소": "대한민국 헌법재판소", "헌재": "대한민국 헌법재판소",
    "문화체육관광부": "문화체육관광부", "문체부": "문화체육관광부",
    "농림축산식품부": "농림축산식품부", "농식품부": "농림축산식품부",
    "해양수산부": "해양수산부", "해수부": "해양수산부",
    "산업통상자원부": "산업통상자원부", "산업부": "산업통상자원부", "산자부": "산업통상자원부",
}
# A place name is weaker evidence than an institution name: it is often just where something happened, and
# two syllables collide easily ("강원" sits in the dateline of every DMZ story, which was pulling the
# provincial office ahead of 판문점). So regions are tried AFTER the topic shots, not before them.
REGION_LOCATION = {
    "부산": "부산광역시청", "대구": "대구광역시청", "광주": "광주광역시청",
    "제주": "제주특별자치도청", "경기도": "경기도청", "울산": "울산광역시청",
    "성남": "성남시청", "고양시": "고양시청", "전북": "전북특별자치도청",
    "강원": "강원특별자치도청", "경북": "경상북도청",
}
# topic-relevant establishing shots (hook.detect_topic), tried BEFORE the
# frame pool above — a story about 북한/평양 gets DMZ/Panmunjom imagery
# instead of a random Seoul landmark that has nothing to do with it (a real
# shipped case: "Seoul Station" signage on screen while the subtitle talked
# about a Pyongyang hospital). Every title here was verified by hand against
# the live ko.wikipedia lead image, not just that it resolves — a bare
# concept title can silently point at the WRONG country's building ("대법원"
# -> US Supreme Court, "헌법재판소" -> Taiwan's Judicial Yuan on ko.wikipedia,
# which is exactly why those two are still deliberately absent). "주한일본
# 대사관" is deliberately excluded too — its verified lead photo includes a
# comfort-women statue in frame, too charged for neutral filler on an
# unrelated story.
_TOPIC_LOCATION = {
    "north_korea": ["판문점", "평양", "임진각", "통일전망대", "휴전선"],
    "un": ["유엔본부"],
    "us": ["주한미국대사관"],
    "china": ["주한중국대사관"],
    "economy": ["기획재정부", "한국은행", "남대문시장", "부산항"],
}

_S = requests.Session()
_S.headers["User-Agent"] = UA


@dataclass
class ImageAsset:
    path: str
    title: str
    author: str
    license: str
    source_url: str
    query: str
    kind: str = "photo"          # photo | portrait
    width: int = 0
    height: int = 0
    is_lead: bool = False        # portrait of the story's subject (pick_actor)

    def credit_line(self) -> str:
        return f"{self.title or 'image'} — {self.author or 'Unknown'} ({self.license or 'CC'}) {self.source_url}".strip()


# --------------------------------------------------------------------------- #
# wikipedia / commons lookups
# --------------------------------------------------------------------------- #
def _wp_summary(title: str) -> dict | None:
    for _ in range(3):
        try:
            r = _S.get(f"https://ko.wikipedia.org/api/rest_v1/page/summary/{title}", timeout=TIMEOUT)
            if r.status_code == 200 and r.text.lstrip().startswith("{"):
                return r.json()
            if r.status_code in (404, 302):
                return None
        except Exception:
            pass
        time.sleep(0.8)
    return None


def _commons_info(filename: str) -> dict | None:
    try:
        r = _S.get(
            "https://commons.wikimedia.org/w/api.php",
            params={"action": "query", "titles": f"File:{filename}",
                    "prop": "imageinfo", "iiprop": "url|extmetadata|mime|size",
                    "iiurlwidth": "1600", "format": "json"},
            timeout=TIMEOUT,
        )
        if not r.text.lstrip().startswith("{"):
            return None
        pages = list((r.json().get("query") or {}).get("pages", {}).values())
        info = (pages[0].get("imageinfo") or [None])[0] if pages else None
        if not info or info.get("mime") not in ("image/jpeg", "image/png"):
            return None
        meta = info.get("extmetadata") or {}
        return {
            "url": (info.get("thumburl") or info.get("url") or "").split("?")[0],
            "author": clean_text(re.sub("<[^>]+>", "", (meta.get("Artist") or {}).get("value", ""))),
            "license": (meta.get("LicenseShortName") or {}).get("value", "") or "CC",
            "source_url": info.get("descriptionurl", ""),
            "width": info.get("width", 0), "height": info.get("height", 0),
            "taken": (meta.get("DateTimeOriginal") or {}).get("value", ""),
        }
    except Exception:
        return None


def _taken(info: dict) -> tuple[int, int] | None:
    """(year, month) the picture was taken, from Commons' own metadata — the file NAME often carries no date."""
    m = re.search(r"(?<!\d)((?:19|20)\d{2})-(\d{2})", str(info.get("taken") or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _resolve(title: str, person: bool) -> dict | None:
    s = _wp_summary(title)
    if person and s and s.get("type") == "disambiguation":
        # a real shipped case: "김민석" alone is a disambiguation page (a
        # dozen athletes/singers/actors share the name) — the sitting
        # 더불어민주당 대표 (former PM) never got a portrait at all, so a
        # co-mentioned but unrelated person's photo silently became the
        # video's dominant face instead. "(정치인)" is Wikipedia's own
        # standard disambiguator for "politician" — only trusted here when
        # IT resolves to a genuine standard biography (never a guess: if the
        # suffix is itself ambiguous or missing, this still correctly
        # returns None below, same as before).
        s2 = _wp_summary(f"{title} (정치인)")
        if s2 and s2.get("type") == "standard":
            s = s2
    if not s or s.get("type") != "standard":
        return None
    img = (s.get("originalimage") or {}).get("source") or (s.get("thumbnail") or {}).get("source", "")
    img = img.split("?")[0]
    if not img or ".svg" in img.lower() or "/commons/" not in img:
        return None
    filename = unquote(img.split("/commons/")[-1].split("/")[-1])
    filename = re.sub(r"^\d+px-", "", filename)
    if filename.startswith("thumb"):
        filename = unquote(img).split("/")[-2]
    info = _commons_info(filename)
    if not info:
        return None
    if person and info["width"] and info["width"] < 300:
        return None
    info["title"] = clean_text(re.sub(r"\.\w+$", "", filename).replace("_", " "))
    info["file"] = filename
    info["article"] = str(s.get("titles", {}).get("canonical") or s.get("title") or title)
    return info


# --------------------------------------------------------------------------- #
# download + cache
# --------------------------------------------------------------------------- #
def _download(url: str, cache_dir: Path) -> tuple[Path, int, int] | None:
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()
    hit = cache_dir / f"{key}.jpg"
    if hit.exists() and hit.stat().st_size > 4096:
        try:
            from PIL import Image
            with Image.open(hit) as im:
                return hit, im.width, im.height
        except Exception:
            return hit, 0, 0
    try:
        r = _S.get(url, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.content
        if not (4096 < len(data) < MAX_BYTES):
            return None
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if im.width < MIN_W or im.height < MIN_H:
            return None
        im.convert("RGB").save(hit, "JPEG", quality=88)
        return hit, im.width, im.height
    except Exception as exc:
        log.debug("download failed %s: %s", url, exc)
        return None


def _make_asset(info: dict, query: str, kind: str, cache_dir: Path) -> ImageAsset | None:
    got = _download(info["url"], cache_dir)
    if not got:
        return None
    path, w, h = got
    a = ImageAsset(path=str(path), title=info.get("title", query), author=info["author"],
                   license=info["license"], source_url=info["source_url"], query=query,
                   kind=kind, width=w or info.get("width", 0), height=h or info.get("height", 0))
    path.with_suffix(".json").write_text(json.dumps(asdict(a), ensure_ascii=False), encoding="utf-8")
    return a


def _pretty_file(filename: str) -> str:
    """'President_Lee_Jae_Myung_20260306.jpg' -> 'President Lee Jae Myung 20260306' — the form an asset (and
    so the asset memory) carries."""
    return clean_text(re.sub(r"\.\w+$", "", filename).replace("_", " "))


def _portrait_infos(name: str, cfg: Settings, n: int = 1) -> list[dict]:
    """Up to `n` DIFFERENT photos of this person, least-recently-used first. One per person meant the
    president looked identical in every video, and that one face then filled the video (user, 2026-10-06)."""
    info = _resolve(name, person=True)
    # '조국' is the article about the FATHERLAND, '김문수' once pointed at a businessman: a name can resolve to
    # a standard article that is not this politician at all, and then his whole Commons category (20 photos
    # for 조국) is unreachable while a stranger's picture carries his story. Wikipedia's own disambiguator is
    # the answer, and it is used only when the plain article is POSITIVELY not a human.
    if not info or not people.is_person(str(info.get("article") or ""), cfg):
        alt = _resolve(f"{name} (정치인)", person=True)
        if alt and people.is_person(str(alt.get("article") or ""), cfg):
            info = alt
        elif info:
            return []                                    # a non-person's photo is never this person's face
    if not info:
        return []
    files = people.photo_files(name, cfg, article_title=str(info.get("article") or name))
    lead_file = people.norm_file(info.get("file") or "")
    files = [people.norm_file(f) for f in [lead_file] + files if f]
    files = list(dict.fromkeys(f for f in files if f))
    if len(files) < 2:
        return [info]
    # QUALITY first, then rotation. Rotating over the whole pool by "used lately?" alone walked into its long
    # tail as soon as the good solo shots had run (a masked 2021 governor, a 1976 snapshot, a group photo as the
    # only face of a 김민석 story: published 2026-11-30/12-01). So: good photos (tier 0-1) by least recently
    # used, then group/event shots, and the wrong era/role only when fewer than two better ones exist at all.
    tokens = people.photo_tokens(cfg, str(info.get("article") or name), name)
    since = PRESIDENT_SINCE if name == PRESIDENT_NAME else None
    ranked = people.tiered(files, tokens, since)
    good = [p for p in ranked if p[1] < 3]
    pool = good if len(good) >= 2 else ranked
    # the memory stores the pretty file title (that is what an asset carries), so compare on the same string
    used_at = asset_memory._load(cfg)

    def order(p: tuple[str, int]) -> tuple[int, float]:
        f, tier = p
        return (0 if tier <= 1 else 1 if tier == 2 else 2, used_at.get(_pretty_file(f), 0.0))

    out: list[dict] = []
    skipped: list[str] = []
    for candidate, _tier in sorted(pool, key=order):      # stable: ties keep the ranking order
        if len(out) >= max(1, n):
            break
        if candidate == lead_file:
            out.append(info)                             # the article's own lead image, already resolved
            continue
        got = _commons_info_retry(candidate)
        if not got or not got.get("url"):
            skipped.append(f"lookup failed: {candidate}")
            continue
        # the SAME floor `_download` applies: a photo of 337x464 passed a 300px check here and was then thrown
        # away at download, so a person with 21 photos came out of the pipeline with ONE (김민석, 2026-12-01)
        if (got.get("width") or 0) < MIN_W or (got.get("height") or 0) < MIN_H:
            skipped.append(f"too small ({got.get('width')}x{got.get('height')}): {candidate}")
            continue
        if got["url"] in {o.get("url") for o in out}:
            continue
        taken = _taken(got)
        if taken and (taken[0] < 2000 or taken[0] <= time.gmtime().tm_year - people.OLD_AFTER_YEARS
                      or (since and taken < since)):
            skipped.append(f"taken {taken[0]}-{taken[1]:02d}: {candidate}")     # the date the NAME did not carry
            continue
        got["title"] = _pretty_file(candidate)
        got["file"] = candidate
        out.append(got)
    out = out or [info]
    # said out loud so a video showing one face ten times can be explained from its log (CI once returned a
    # single photo for a person with 21 — and nothing recorded why)
    log.info("faces for %s: %d of %d [%s]%s", name, len(out), len(files),
             " | ".join(str(o.get("title") or o.get("file") or "?")[:40] for o in out),
             f" — skipped {len(skipped)}: {'; '.join(skipped[:4])}" if skipped else "")
    return out


_RETRY_PAUSE = 0.7


def _commons_info_retry(filename: str) -> dict | None:
    """One more try after a short pause: from a shared CI address Commons now and then answers a lookup with an
    error page, and a photo lost that way left the person with a single shot."""
    got = _commons_info(filename)
    if got is None:
        time.sleep(_RETRY_PAUSE)
        got = _commons_info(filename)
    return got


def _rotating_portrait(name: str, cfg: Settings) -> dict | None:
    """The single best photo of this person right now (the rotating one)."""
    got = _portrait_infos(name, cfg, 1)
    return got[0] if got else None


def _wikidata_portrait(name: str, cfg: Settings) -> dict | None:
    """A portrait for someone without a usable ko.wikipedia article: Wikidata says who they are (see
    people.py), Commons serves the file."""
    filename = people.photo_file(name, cfg)
    if not filename:
        return None
    info = _commons_info(filename)
    if info and info.get("url"):
        info.setdefault("title", filename)
        return info
    return None


# the part of a Korean place name that its photos are actually named after: '제주특별자치도청' -> '제주'
# (its files read '제주도청 제1청사'), '남대문시장' -> '남대문'
_PLACE_TAIL = re.compile(r"(특별자치시청|특별자치도청|광역시청|특별자치시|특별자치도|광역시|특별시|"
                         r"시청|도청|구청|국제공항|공항|시장|공원|광장|역)$")


def neutral_shots(files: list[str], title: str = "") -> list[str]:
    """Which of a place's pictures can open an unrelated story: no rally, no disaster, no event held there,
    nothing historic (a 1965 aerial view is not today's establishing shot). The ones whose name says they are
    OF this place come first; the others stay behind them rather than being thrown away."""
    # A photo that names a politician is a PORTRAIT, wherever it is filed. It must come through the portrait
    # path, where the card actually names that person — never as anonymous filler: '이재명-경기도.jpg' sits in
    # the Gyeonggi provincial office's category, and as a location shot it would have put his face on a card
    # about somebody else (caught live, 2026-10-06).
    from .hook import POLITICIANS
    known = set(POLITICIANS) | {PRESIDENT_NAME}
    out = [f for f in dict.fromkeys(f for f in files if f)
           if not any(w in f.lower().replace("국회의사당", "") for w in _NOT_NEUTRAL)     # 국[회의]사당 is not a 회의
           and not _OLD_YEAR.search(f)
           and not _NOT_NEUTRAL_EN.search(f) and not _FANCAM.match(f)
           and not any(who in f for who in known)]
    core = _PLACE_TAIL.sub("", str(title or "")).strip()
    if len(core) >= 2:
        out.sort(key=lambda f: core not in f)            # stable: keeps the original order within each group
    return out[:PLACE_SHOTS]


def _place_files(title: str, cfg: Settings) -> list[str]:
    """Every usable picture in this place's own article, cached for a month — so a location is a SET of shots,
    not one photo that every video reuses until it ages out of the memory."""
    from . import people
    cache = people._load(cfg)
    key = f"place::{PLACE_CACHE_VER}::{title}"
    hit = cache.get(key)
    if isinstance(hit, dict) and time.time() - float(hit.get("ts", 0)) < people.CACHE_DAYS * 86400:
        return list(hit.get("files") or [])
    try:
        files = [people.norm_file(f) for f in people.article_images(title, _S)]
        # '대한민국 국회의사당' uses no file in its text — the photo comes from Wikidata, so the article sweep
        # found nothing for the location this project uses most. Its Commons category has the rest.
        qid = people._entity_of_article(title, _S)
        if qid:
            r = _S.get(people.API, params={"action": "wbgetentities", "ids": qid,
                                           "props": "claims|sitelinks", "format": "json"}, timeout=TIMEOUT)
            ent = ((r.json().get("entities") or {}).get(qid) or {}) if r.status_code == 200 else {}
            cats = list(people._values(ent.get("claims", {}), "P373"))
            sl = str(((ent.get("sitelinks") or {}).get("commonswiki") or {}).get("title", ""))
            if sl.startswith("Category:") and sl[9:] not in cats:
                cats.append(sl[9:])
            for cat in cats:
                for f in people._category_members(cat, _S, limit=60) + people._category_photos(cat, _S):
                    f = people.norm_file(f)
                    if f not in files:
                        files.append(f)
    except Exception as exc:
        log.debug("place photos failed for %s: %s", title, exc)
        return []
    files = neutral_shots(files, title)
    cache[key] = {"ts": time.time(), "files": files}
    people._save(cfg, cache)
    return files


def _verified_place_infos(files: list[str], cfg: Settings, n: int) -> list[dict]:
    """The hand-checked shots of a place, the one used longest ago first."""
    seen = asset_memory.recent(cfg)
    out: list[dict] = []
    for candidate in sorted(files, key=lambda f: _pretty_file(f) in seen):
        if len(out) >= max(1, n):
            break
        got = _commons_info_retry(candidate)
        if got and got.get("url") and (got.get("width") or 0) >= MIN_W \
                and got["url"] not in {o.get("url") for o in out}:
            got["title"] = _pretty_file(candidate)
            got["file"] = candidate
            out.append(got)
    return out


def _location_infos(title: str, cfg: Settings, n: int = 1) -> list[dict]:
    """This place, but not the same shot as the last video that used it."""
    if title in VERIFIED_PLACE_FILES:                    # a place whose article cannot be trusted to lead with its building
        return _verified_place_infos(VERIFIED_PLACE_FILES[title], cfg, n)
    info = _resolve(title, person=False)
    if not info:
        return []
    from . import people
    lead = people.norm_file(info.get("file") or "")
    # the article's OWN picture is not exempt from "neutral filler": the stadium's is an AFC Champions League
    # final, a square's is the rally — it opened two of two built videos on 2026-12-23 (a gallery photo with
    # the same name was already kept out). Such a place falls back to its neutral gallery shots, or to nothing.
    rejected = bool(lead) and not neutral_shots([lead], title)
    if rejected:
        lead = ""
    seen = asset_memory.recent(cfg)
    if n <= 1 and lead and _pretty_file(lead) not in seen:
        return [info]            # its usual shot has not run lately — no reason to go looking for another
    files = list(dict.fromkeys([f for f in [lead] + _place_files(title, cfg) if f]))
    if not files:
        return [] if rejected else [info]
    if not rejected and len(files) < 2:
        return [info]
    out: list[dict] = []
    for candidate in sorted(files, key=lambda f: _pretty_file(f) in seen):
        if len(out) >= max(1, n):
            break
        if candidate == lead:
            out.append(info)
            continue
        got = _commons_info(candidate)
        if got and got.get("url") and (got.get("width") or 0) >= MIN_W \
                and got["url"] not in {o.get("url") for o in out}:
            got["title"] = _pretty_file(candidate)
            got["file"] = candidate
            out.append(got)
    return out or ([] if rejected else [info])


def collect_images(
    entities: Entities, frame: Frame, headline: str, cfg: Settings | None = None,
    body_text: str = "", want: int = 0, also_people: list[str] | None = None,
) -> list[ImageAsset]:
    """`want` is how many pictures the video actually needs (one per scene, ideally). IMAGE_MAX_COUNT is the
    floor: with six photos spread over 11-19 scenes, every photo came back two or three times inside the same
    video (user, 2026-10-06)."""
    cfg = cfg or settings
    if not cfg.image_enabled:
        return []
    cache_dir = Path(cfg.image_cache_dir or "assets/cache/images")
    cache_dir.mkdir(parents=True, exist_ok=True)
    want = min(MAX_IMAGES, max(2, cfg.image_max_count, want))

    h = clean_text(headline)
    topic = detect_topic(headline, body_text)
    # People to try for a portrait, most-relevant first:
    #   1) the story's lead actor (the poster face — only if a real person named
    #      in the headline; pick_actor falls back to politicians[0] / an
    #      institution for the on-screen label even when nobody is named, and
    #      that must never become the poster face),
    #   2) the sitting president whenever he himself is that headline-named lead,
    #   3) every other politician named in the HEADLINE (earliest first),
    #   4) then politicians named only in the cluster BODY — the user wants
    #      person-centric footage, so related people are fair game for the
    #      interior cards (video._assign_images still only lays a face under a
    #      card that names that person, or the subject on the setup cards).
    # Every candidate still has to resolve to a normal Wikipedia biography with a
    # raster photo (`_resolve(..., person=True)`), so a face is never guessed.
    lead = pick_actor(headline, entities, frame)
    # Only picture people who are KNOWN political figures — their Korean-Wikipedia
    # lead image is a proper portrait. Minor names resolved by shape alone tend to
    # pull an off-topic pre-politics photo (an athlete's medal shot, etc.), so we
    # deliberately fall back to a location for them rather than show that.
    lead_is_person = bool(lead) and (lead in entities.politicians or lead == PRESIDENT_NAME)
    in_head = sorted((n for n in entities.politicians
                      if n and n in h and n != PRESIDENT_NAME), key=h.find)
    # politicians named only in the cluster BODY — related people, capped: they
    # only ever surface on a card that names them (video._assign_images pass 1).
    in_body = [n for n in entities.politicians
               if n and n not in in_head and n != PRESIDENT_NAME and n != lead][:2]
    # `PRESIDENT_NAME in h` used to gate this too — a real shipped case: a
    # presidential press-conference headline read "이 대통령, 18일
    # 기자회견..." (an honorific short form), which never literally contains
    # "이재명", so the president got NO portrait at all and an unrelated
    # politician's photo silently became assets[0] instead. Safe to drop
    # here specifically: there is only ever ONE president, so once
    # `lead == PRESIDENT_NAME` is already true there's no "which person"
    # ambiguity left to guard against the way there still is for `subject`
    # below (entities.lead_actor's politicians[0] fallback can pick a
    # DIFFERENT politician than the one actually in this headline when
    # several are mentioned in the cluster's combined text — that ambiguity
    # is why `subject` still requires `lead in h`).
    want_pres = bool(entities.president) and lead == PRESIDENT_NAME
    # Anyone standing next to a role in the headline ("강훈식 비서실장") is a person too, even when the
    # hand-written POLITICIANS list has never heard of them — people.photo_file() checks with Wikidata who
    # they are before any face is used. Without this, most of a month's names got no portrait at all and
    # their stories fell back to a building (live audit 2026-09-30).
    headline_people = [n for n in candidate_people(h) if n != PRESIDENT_NAME]
    if not lead_is_person and lead in headline_people:
        lead_is_person = True
    subject = lead if (lead_is_person and lead in h) else ""   # the poster face
    names: list[str] = []
    for n in ([subject] if subject else []) + \
             ([PRESIDENT_NAME] if want_pres else []) + list(also_people or []) + in_head + headline_people + in_body:
        if n and n not in names:
            names.append(n)

    # location titles: TOPIC-specific first (detect_topic — 북한/유엔/미국/…),
    # then frame-specific, then the general pool SHUFFLED with a per-story
    # seed so back-to-back videos don't show the same 4 photos.
    import random as _rnd
    pool = list(LOCATION_POOL)
    _rnd.Random(clean_text(headline)).shuffle(pool)
    # an institution named in the headline gets its own building before anything generic
    named = [title for word, title in MINISTRY_LOCATION.items() if word in h]
    regions = [title for word, title in REGION_LOCATION.items() if word in h]
    # the frame list always leads with the same building, so the same photo opened video after video (four
    # out of five were the National Assembly). What recent videos used goes to the back of the queue —
    # but only WITHIN its own tier: applied to the whole list, a never-used landmark from the generic pool
    # jumped ahead of the story's own topic shot as soon as that one had run this week (caught by
    # test_collect_images_tries_topic_locations_before_the_generic_pool, 2026-10-06).
    locs: list[str] = []
    for tier in (named, _TOPIC_LOCATION.get(topic, []), regions,
                 _FRAME_LOCATION.get(frame.kind, []), pool):
        for t in asset_memory.freshest_first(list(tier), cfg):
            if t not in locs:
                locs.append(t)

    assets: list[ImageAsset] = []
    used: set[str] = set()

    n_portraits = 0
    for name in names:
        if len(assets) >= want or n_portraits >= MAX_PORTRAITS:
            break
        # SEVERAL shots of the same person, most of all the story's own face: it appears on half the cards, so
        # with one photo those cards were the same still over and over (user, 2026-10-06).
        room = max(1, min(want - len(assets), MAX_PORTRAITS - n_portraits))
        lead_face = (name == subject) or (want_pres and name == PRESIDENT_NAME)
        infos = _portrait_infos(name, cfg, min(PHOTOS_PER_PERSON if lead_face else 2, room))
        if not infos:
            one = _wikidata_portrait(name, cfg)
            infos = [one] if one else []
        first = True
        for info in infos:
            if len(assets) >= want or n_portraits >= MAX_PORTRAITS:
                break
            if not info or info.get("url") in used:
                continue
            a = _make_asset(info, name, "portrait", cache_dir)
            if not a:
                log.info("portrait of %s dropped at download: %s", name, str(info.get("title") or "?")[:60])
                continue
            # the president counts as the lead face whenever want_pres
            # fired, even on stories where `subject` itself stayed ""
            # (headline used an honorific short form) — no ambiguity
            # left to guard against once we already know it's him. Only the
            # FIRST of his photos is the poster face; the others are the same
            # person from another angle, for the cards in between.
            a.is_lead = first and lead_face
            first = False
            assets.append(a)
            used.add(info["url"])
            n_portraits += 1

    for title in locs:
        if len(assets) >= want:
            break
        for info in _location_infos(title, cfg, 1):
            if not info or info["url"] in used:
                continue
            a = _make_asset(info, title, "photo", cache_dir)
            if a:
                assets.append(a)
                used.add(info["url"])

    log.info("images: %d [%s]%s for %s",
             len(assets), ", ".join(a.query for a in assets) or "none",
             f" topic={topic}" if topic else "", headline[:44])
    return assets
