"""Varied, attention-grabbing longform titles, written the way the shorts' titles are but only from what the article says.

2026-12-10 (owner): "롱폼 제목은 매번 같을 이유가 없다. 숏폼처럼 사람들이 주목할 만한 제목으로." Until then every video
carried the same "5분 브리핑" frame. The model proposes one title per frame (question, key fact, contrast, quotation,
what happens next); the checks here are deterministic and cheap, so a title that invents a number or a quotation, repeats
a recent title, wears the old fixed tag or loses its subject never reaches the (costly) review.

Pure functions only: no import from the shorts package and no model client (the caller passes the answer in).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .title_system import BLOCKED_PHRASES, clean_title

MIN_TITLE, MAX_TITLE = 16, 48
TITLE_PATTERNS = ('질문형', '핵심 사실형', '대비형', '발언형', '다음 일정형')
FIXED_TAGS = ('5분 브리핑', '오늘 정치 5분', '5분 정리')       # the frame every title used to wear
ALWAYS_OK_NUMBERS = {'3', '5'}                                 # "세 가지", "5분": the video's own shape, not a claim
GUIDE = {
    '질문형': '시청자가 답을 알고 싶어지는 물음으로 끝낸다. 형태 예: "(인물·기관) (쟁점), 왜 지금일까?"',
    '핵심 사실형': '원문에서 가장 큰 사실이나 숫자를 앞에 둔다. 형태 예: "(숫자) (대상), (기관)이 밝힌 결과"',
    '대비형': '엇갈린 두 입장이나 전후 변화를 맞세운다. 형태 예: "(A)는 이렇게, (B)는 저렇게… 엇갈린 이유"',
    '발언형': '원문에 실제로 있는 발언 일부를 따옴표로 넣는다. 형태 예: (인물) "(발언 일부)", 무슨 뜻일까?',
    '다음 일정형': '원문이 밝힌 앞으로의 일정·쟁점을 앞세운다. 형태 예: "(일정)까지, (쟁점)은 어떻게 될까?"',
}
_STOP = {'대통령', '정부', '국회', '오늘', '관련', '대한', '위해', '정치', '속보', '종합', '단독', '기자'}


def preferred_pattern(day):
    """The frame to try first on `day` (a date): it moves one step every day, so two days never open alike."""
    return TITLE_PATTERNS[day.toordinal() % len(TITLE_PATTERNS)]


def recent_titles(directory, limit=8):
    """Titles of the latest uploads, newest first, read from the upload receipts that recorded one."""
    found = []
    try:
        files = sorted(Path(directory).glob('longform-*.json'), reverse=True)
    except OSError:
        return found
    for path in files:
        try:
            title = json.loads(path.read_text(encoding='utf-8')).get('title')
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(title, str) and title.strip():
            found.append(title.strip())
        if len(found) >= limit:
            break
    return found


VIEWPOINTS_RULE = ('- 이 영상은 같은 사건을 진보 성향 매체와 보수 성향 매체가 어떻게 다르게 다뤘는지 나란히 보여 주는 영상이다. '
                   '두 시각이 엇갈린다는 점이 제목에서 느껴지게 하되, 어느 쪽이 맞다고 단정하거나 한쪽을 편드는 말은 쓰지 마라.\n')


def title_request(headlines, source, pattern, recent, date_label, viewpoints=False):
    avoid = '\n'.join(f'- {title}' for title in recent) or '- (없음)'
    guide = '\n'.join(f'- {name}: {text}' for name, text in GUIDE.items())
    listing = '\n'.join(f'{n}. {headline}' for n, headline in enumerate(headlines, 1))
    return f'''기준일 {date_label}. 오늘의엔터 정치 영상(5분 분량)의 유튜브 제목 후보를 {len(TITLE_PATTERNS)}개 쓴다.
목표: 정치에 관심 있는 시청자가 피드에서 멈추고 누르고 싶어 하는 제목. 정보는 아래 원문에서만 가져온다.
틀(후보마다 하나씩, 서로 겹치지 않게):
{guide}
규칙:
- {MIN_TITLE}~{MAX_TITLE - 4}자. 인물·기관 이름이나 핵심 쟁점이 앞 15자 안에 오게 한다.
- 원문에 없는 사실·숫자·발언·인과·전망을 쓰지 마라. 숫자와 따옴표 속 말은 원문에 있는 그대로만 쓴다.
- 물음은 원문의 쟁점에서 나온 진짜 궁금증이어야 하고 답을 단정하지 마라.
- 충격·경악·폭로·단독·발칵 같은 자극어, 욕설, 특정 정당·인물 비하, 진영 편들기 금지.
- '5분 브리핑' 같은 고정 꼬리표, 해시태그, 이모지, 대괄호 머리말 금지. 후보마다 문장 틀이 달라야 한다.
- 기관·정책 명칭을 중간에서 자르지 마라.
{VIEWPOINTS_RULE if viewpoints else ''}이번 영상의 이슈(첫 번째가 제목의 중심):
{listing}
최근에 올린 제목과 같은 시작·같은 틀 금지:
{avoid}
오늘 가장 먼저 고려할 틀: {pattern}
JSON 형식: {{"titles":[{{"pattern":"틀 이름","title":"제목"}}]}}
원문(첫 번째 이슈):
{source}'''


def _squash(text):
    return ' '.join(str(text).split())


def _bigrams(text):
    flat = re.sub(r'[\W_]+', '', str(text))
    return {flat[i:i + 2] for i in range(len(flat) - 1)}


def too_alike(title, other):
    a, b = _bigrams(title), _bigrams(other)
    return title[:5] == other[:5] or (bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.7)


def _subject_terms(headline):
    return [t for t in re.findall(r'[가-힣A-Za-z]{2,}', headline) if t not in _STOP]


def title_problems(title, source, headlines, recent):
    """Why a candidate may not be used (empty list: it may go on to the review)."""
    problems = []
    if not MIN_TITLE <= len(title) <= MAX_TITLE:
        problems.append(f'길이 {len(title)}자({MIN_TITLE}~{MAX_TITLE}자 필요)')
    if any(word in title for word in BLOCKED_PHRASES):
        problems.append('자극적 표현')
    if any(tag in title for tag in FIXED_TAGS) or '#' in title:
        problems.append('고정 꼬리표·해시태그')
    plain_source = source.replace(',', '')
    for number in re.findall(r'\d[\d,]*(?:\.\d+)?', title):
        digits = number.rstrip(',.').replace(',', '')
        if digits not in ALWAYS_OK_NUMBERS and digits not in plain_source:
            problems.append(f'원문에 없는 숫자 {number}')
    flat_source = _squash(source)
    for quoted in re.findall(r'[“‘"\'](.{2,60}?)[”’"\']', title):
        core = _squash(quoted).strip(' .,?!…')
        if core and core not in flat_source:
            problems.append(f'원문에 없는 인용 {core[:20]}')
    terms = _subject_terms(headlines[0]) if headlines else []
    if terms and not any((t in title) if len(t) < 3 else (t[:3] in title) for t in terms):
        problems.append('핵심 이슈의 이름이 제목에 없음')
    if any(too_alike(title, old) for old in recent):
        problems.append('최근 제목과 비슷함')
    return problems


def vet_titles(answer, source, headlines, recent, preferred):
    """{'accepted': [titles, best first], 'rejected': [{'title', 'problems'}]} for a model answer.

    The frame preferred for the day comes first; within a frame the model's own order stands.
    """
    items = answer.get('titles') if isinstance(answer, dict) else None
    ranked, rejected, seen = [], [], set()
    for order, item in enumerate(items if isinstance(items, list) else []):
        raw = item.get('title') if isinstance(item, dict) else item
        pattern = str(item.get('pattern') or '') if isinstance(item, dict) else ''
        if not isinstance(raw, str) or not raw.strip():
            continue
        if '\n' in raw.strip():                   # clean_title would glue the lines into one run-on title
            rejected.append(dict(title=raw.strip().replace('\n', ' / '), problems=['여러 줄 제목']))
            continue
        title = clean_title(raw)
        if title in seen:
            continue
        seen.add(title)
        problems = title_problems(title, source, headlines, recent)
        if problems:
            rejected.append(dict(title=title, problems=problems))
        else:
            ranked.append((0 if pattern == preferred else 1, order, title))
    return dict(accepted=[title for *_, title in sorted(ranked)], rejected=rejected)
