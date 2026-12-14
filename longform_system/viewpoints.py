"""2026-12-10: "one event, two readings": a longform that lays the progressive-leaning and the conservative-leaning
coverage of an event the shorts already ran side by side, so a shorts viewer finds the whole picture here.

Owner: besides the 5-minute briefing, "숏폼에서 진행한 정치적 사건을 바탕으로 좌파적 입장과 우파적 입장을 설명하는 영상",
and shorts viewers should flow to it on their own.

The video keeps the briefing's seven sections, so the renderer, the reviews and the upload gate stay the same; only the
three issue sections change their job: 핵심 1 = what is confirmed (wire reports), 핵심 2 = how progressive-leaning outlets
covered it, 핵심 3 = how conservative-leaning outlets covered it. The lean of an outlet is the channel's own coarse label in
config/sources.yaml (the shorts description has always printed it next to each source).

Data only: the research pool, the shorts' topic history and the upload receipts. No model client, no shorts import.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

LABEL = {'facts': '확인된 사실', 'left': '진보 성향 매체', 'right': '보수 성향 매체'}
SHORTS_WINDOW_HOURS = 72
# The schedule builds the briefing every day until the two-readings format has produced a correct video from real
# articles (12-11: no event found; 12-13: the draft died and its retries resumed the dead draft, so the day went
# without an upload). A manual run can still ask for it with `format=viewpoints`.
SCHEDULED = False
_STOP = {'대통령', '정부', '국회', '오늘', '관련', '대한', '위해', '정치', '속보', '종합', '단독', '기자', '사설', '칼럼'}


def tokens(text):
    """Content words by their first three letters, so a particle or ending ('조희대의', '탄핵소추안이') does not hide a shared word."""
    words = set(re.findall(r'[가-힣A-Za-z]{2,}', str(text or ''))) - _STOP
    return {word[:3] if len(word) > 3 else word for word in words}


def side(article):
    lean = article.get('lean')
    return lean if lean in ('left', 'right', 'wire') else 'other'


def format_for(day, override=''):
    """The briefing, unless a manual run names a format; with SCHEDULED on, odd days are two readings."""
    choice = str(override or '').strip().lower()
    if choice in ('brief', 'viewpoints'):
        return choice
    return 'viewpoints' if SCHEDULED and day.toordinal() % 2 == 1 else 'brief'


def is_viewpoints(stories):
    return bool(stories) and isinstance(stories[0], dict) and stories[0].get('role') == 'facts'


def related(lead, articles):
    """The articles that report the same event as `lead`: two shared headline words, or one shared word plus the rest
    of the headline's words in the opening of the article (an editorial rarely repeats a wire headline)."""
    mine = tokens(lead['title'])
    found = [lead]
    for other in articles:
        if other['url'] == lead['url']:
            continue
        theirs = tokens(other['title'])
        shared = mine & theirs
        if len(shared) >= 2:
            found.append(other)
        elif shared and len(mine & (theirs | tokens(str(other.get('body', ''))[:800]))) >= 4:
            found.append(other)
    return found


def recent_shorts(path, current, hours=SHORTS_WINDOW_HOURS):
    """Shorts the channel published lately, newest first: [{'video_id', 'headline'}] from data/topic_history.json.

    A video may carry two topics (two rows with one video id); every (video, headline) pair is kept once.
    """
    try:
        rows = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    cutoff = current.timestamp() - hours * 3600
    found, seen = [], set()
    for row in sorted((r for r in rows if isinstance(r, dict)), key=lambda r: r.get('published_ts') or 0, reverse=True):
        video, headline = row.get('remote_id'), str(row.get('headline') or '').strip()
        if not video or not headline or row.get('platform') != 'youtube' or (row.get('published_ts') or 0) < cutoff:
            continue
        if (video, headline) not in seen:
            seen.add((video, headline))
            found.append(dict(video_id=str(video), headline=headline))
    return found


def _stories(lead, group):
    chosen = {'wire': [lead], 'left': [], 'right': []}
    for article in sorted(group, key=lambda a: -float(a.get('weight', .5))):
        kind = side(article)
        if kind not in chosen or article in chosen[kind] or len(chosen[kind]) >= 2:
            continue
        if kind != 'wire' and any(x['name'] == article['name'] for x in chosen[kind]):
            continue                                           # two articles of one outlet are one voice
        chosen[kind].append(article)
    return [dict(headline=chosen[kind][0]['title'], sources=chosen[kind], role=role, format='viewpoints',
                 label=LABEL[role])
            for role, kind in (('facts', 'wire'), ('left', 'left'), ('right', 'right'))]


def pick(articles, shorts=()):
    """{'stories': [facts, left, right], 'topic', 'shorts': [matching shorts]} for the best event covered by a wire
    report, a progressive-leaning and a conservative-leaning outlet; None when no event has all three.

    An event a recent short already covered wins (that is the shorts viewer's way in); then the one reported by the most
    outlets.
    """
    best, best_key = None, None
    for lead in (a for a in articles if side(a) == 'wire'):
        group = related(lead, articles)
        kinds = {side(a) for a in group}               # the lead is a wire report, so only the two sides can be missing
        if not {'left', 'right'} <= kinds:
            continue
        words = set().union(*(tokens(a['title']) for a in group))
        linked = [s for s in shorts if len(tokens(s['headline']) & words) >= 2]
        key = (len(linked) > 0, len(linked), len({a['name'] for a in group}), lead['published'])
        if best_key is None or key > best_key:
            best, best_key = (lead, group, linked), key
    if best is None:
        return None
    lead, group, linked = best
    stories = _stories(lead, group)
    return dict(stories=stories, topic=lead['title'], shorts=linked[:3])


def event_candidates(rows, shorts=(), limit=4):
    """Events among headline-level `rows` that a wire report, a progressive-leaning and a conservative-leaning outlet all
    cover: [(lead, {'wire': [...], 'left': [...], 'right': [...]})], best first, each outlet's articles closest to the
    lead's headline first.

    research.collect() cannot feed this: it keeps the 54 newest-and-heaviest rows, and the wire agencies outweigh the
    outlets that carry the two readings. An event a recent short covered wins, then the one whose two sides match the
    wire headline best, then the one most outlets reported.
    """
    found = []
    for lead in (r for r in rows if side(r) == 'wire'):
        mine = tokens(lead['title'])
        close = {}
        for other in related(lead, rows):
            if other['url'] != lead['url']:
                close[other['url']] = (len(mine & tokens(other['title'])), other)
        by_side = {kind: [a for _, a in sorted((v for v in close.values() if side(v[1]) == kind),
                                               key=lambda v: (-v[0], -float(v[1].get('weight', .5))))]
                   for kind in ('wire', 'left', 'right')}
        if not by_side['left'] or not by_side['right']:
            continue
        words = set().union(*(tokens(a['title']) for _, a in close.values()), mine)
        linked = [s for s in shorts if len(tokens(s['headline']) & words) >= 2]
        nearest = min(close[by_side['left'][0]['url']][0], close[by_side['right'][0]['url']][0])
        outlets = len({a['name'] for _, a in close.values()} | {lead['name']})
        found.append(((len(linked) > 0, len(linked), nearest, outlets, lead['published']), lead, by_side))
    found.sort(key=lambda f: f[0], reverse=True)
    chosen, taken = [], set()
    for _, lead, by_side in found:                     # two wire headlines of one event are one event
        urls = {a['url'] for kind in ('left', 'right') for a in by_side[kind][:2]}
        if urls & taken:
            continue
        taken |= urls
        chosen.append((lead, by_side))
        if len(chosen) == limit:
            break
    return chosen


def gather(candidates, fetch_text, per_side=2, tries=4):
    """The articles of the first candidate event whose three sides all have text: [{**row, 'body': text}], or [].

    `fetch_text(url)` is '' for a page that cannot be read or is too short to quote; the next headline of that side
    is tried (at most `tries` pages per side), and an event with a side that never yields text is dropped.
    """
    for lead, by_side in candidates:
        got = []
        for kind in ('wire', 'left', 'right'):
            pool = ([lead] if kind == 'wire' else []) + by_side[kind]
            taken, outlets = [], set()
            for article in pool[:tries]:
                if len(taken) >= per_side:
                    break
                if kind != 'wire' and article['name'] in outlets:
                    continue                           # two articles of one outlet are one voice
                text = fetch_text(article['url'])
                if text:
                    taken.append({**article, 'body': text})
                    outlets.add(article['name'])
            got += taken
        if {side(a) for a in got} >= {'wire', 'left', 'right'}:
            return got
    return []


def find_event(shorts, rows, fetch_text):
    """pick() over the full text of the best events found among the headline rows; None when no event has all three sides."""
    articles = gather(event_candidates(rows, shorts), fetch_text)
    return pick(articles, shorts) if articles else None


def outlet_leans(stories):
    """{'경향신문': 'left', '연합뉴스': 'wire', ...}: the first word of each source's name, by the lean the channel gave the feed."""
    found = {}
    for story in stories:
        for source in story['sources']:
            words = str(source.get('name', '')).split()
            if words:
                found.setdefault(words[0], side(source))
    return found


def lean_note(stories):
    """Prompt text that tells the writer which outlet is which, so a wire agency is never called progressive."""
    leans = outlet_leans(stories)
    names = lambda kind: ', '.join(n for n, k in leans.items() if k == kind) or '없음'
    return (f"매체 분류(채널이 정한 대략적인 구분): 진보 성향 = {names('left')} / 보수 성향 = {names('right')} / "
            f"통신·방송 = {names('wire')}. 통신·방송 매체에는 진보나 보수라는 말을 붙이지 마라. "
            "한쪽 매체나 그 쪽 정당·인물의 말을 다른 쪽 매체의 보도로 옮기지 마라. 위에 없는 매체 이름은 쓰지 마라.")


_LABELLED = re.compile(r'(?P<lean>진보|보수)\s*성향(?:으로\s*분류되는|의)?\s*(?:매체|언론)?(?:인|는|가|로)?\s*(?P<name>[가-힣A-Za-z0-9]{2,12})')
_CALLED = re.compile(r'(?P<name>[가-힣A-Za-z0-9]{2,12}?)(?:은|는|이|가)?\s*(?P<lean>진보|보수)\s*성향')


def mislabeled_outlets(text, stories):
    """Raises when the narration puts an outlet on the wrong side ("진보 성향 매체인 연합뉴스"): the one error that turns a
    two-readings video from a comparison into a misstatement about who said what."""
    leans = outlet_leans(stories)
    want = {'진보': 'left', '보수': 'right'}
    for pattern in (_LABELLED, _CALLED):
        for found in pattern.finditer(str(text)):
            for known, kind in leans.items():
                if found.group('name').startswith(known) and kind != want[found.group('lean')]:
                    raise RuntimeError(f"Outlet on the wrong side: {known} is not a {found.group('lean')} 성향 매체")


def plain_title(topic):
    """The title used when no creative title passes the checks: it says what the video is."""
    subject = re.sub(r'\s+', ' ', str(topic or '')).strip()
    subject = subject[:26].rstrip(' ,·')
    return f'{subject}, 진보·보수 매체는 어떻게 다르게 봤나'


def description_head(stories, shorts, with_sources=True):
    """The lines that open the description: what this video is, how its two sides are labelled, the shorts it grew from.

    `with_sources` adds each source under its side's label; the general source list further down already names them,
    so a description near the platform's size limit can do without.
    """
    lines = ['▶ 같은 사건을 진보 성향 매체와 보수 성향 매체는 어떻게 다르게 다뤘을까요?',
             '확인된 사실 → 진보 성향 매체 보도 → 보수 성향 매체 보도 순서로, 각 매체 보도에 담긴 내용만 나란히 보여 드립니다. '
             '어느 쪽이 옳은지는 판단하지 않습니다. 매체의 진보·보수 구분은 채널이 보도 성향을 참고해 붙인 대략적인 분류입니다.']
    if shorts:
        lines += ['', '■ 이 사건을 먼저 다룬 쇼츠']
        lines += [f"- {row['headline']}: https://www.youtube.com/shorts/{row['video_id']}" for row in shorts]
    if with_sources:
        lines += ['', '■ 시각별 출처']
        for story in stories:
            for source in story['sources']:
                lines.append(f"- {story.get('label', '')} · {source['name']}: {source['url']}")
    return '\n'.join(lines)
