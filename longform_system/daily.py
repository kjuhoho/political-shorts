"""Independent evidence -> script -> review -> render -> publish pipeline."""
import argparse
import json
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path
from .research import ROOT, now, collect, select, evidence
from .llm import Writer
from .guards import (validate, validate_claims, review, accepted, relaxed_accepted, unsupported_dates, scrub_dates,
                     describe_dates, safety_review, UNGROUNDED)
from .renderer import render
from .title_system import build_title_package
from .title_ideas import preferred_pattern, recent_titles, title_request, vet_titles
from .ledger import digest_file
from .media_check import check as check_media
from .editorial import GENERATION_ORDER, direction as editorial_direction, sentences, unlabeled
from .viewpoints import (description_head, find_event, format_for, is_viewpoints, lean_note, mislabeled_outlets, pick,
                         plain_title, recent_shorts)

SECTIONS = [('0:00–0:20','훅',34), ('0:20–0:50','맥락',51),
            ('0:50–1:45','핵심 1',93), ('1:45–2:40','핵심 2',93),
            ('2:40–3:30','핵심 3',85), ('3:30–4:20','시사점',85),
            ('4:20–5:00','요약 + 예고',69)]


# (structure line, stance line, recap line) of the section prompt. The briefing's text stays byte-identical: resumed
# attempts find their cached model answers by prompt text.
PROMPT_LINES = {
    'brief': ('전체 구조: 훅→맥락→이슈 세 가지→시사점→요약과 예고.',
              '확인된 사실→왜 중요한가를 설명하라. 주장과 사실을 구분. 자료 속 반론을 반영하고,\n'
              '쟁점에 반론이 없으면 이번에 확보한 자료에서 상대 입장을 확인하지 못했다고 밝혀라.\n'
              '동일한 주장을 반론이라고 부르거나, 원문에 없는 가상의 반론을 덧붙이지 마라.',
              "요약 구간이면 세 이슈를 하나씩 빠짐없이 요약하고 '내일은 후속 발표가 나왔는지 확인하겠습니다'처럼\n"
              '확인 계획을 예고하되, 확정되지 않은 사건을 내일 발생한다고 약속하지 마라.'),
    'viewpoints': ('전체 구조: 훅→맥락→확인된 사실→진보 성향 매체의 시각→보수 성향 매체의 시각→두 시각이 갈리는 지점→요약과 예고. '
                   '같은 사건을 두 갈래 매체가 어떻게 다르게 다뤘는지 나란히 보여 주는 영상이다.',
                   '확인된 사실과 매체의 주장·해석을 구분하라. 이 구간이 맡은 쪽의 보도만 자료 그대로 귀속해서 설명하고, '
                   '자료에 없는 반론이나 상대 입장을 덧붙이지 마라. 어느 쪽이 맞는지 판단하지 마라.',
                   "요약 구간이면 확인된 사실, 진보 성향 매체의 시각, 보수 성향 매체의 시각을 하나씩 빠짐없이 요약하고 어디서 갈렸는지 밝힌 뒤 "
                   "'내일은 후속 발표가 나왔는지 확인하겠습니다'처럼 확인 계획을 예고하되, 확정되지 않은 사건을 내일 발생한다고 약속하지 마라."),
}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def headline_rows(days=2):
    """Every feed's recent headlines, no page fetched: the rows viewpoints.event_candidates() reads."""
    import calendar
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta
    import feedparser
    import yaml
    from .research import KST, blocked, fetch
    cutoff = now() - timedelta(days=days)
    feeds = yaml.safe_load((ROOT/'config/sources.yaml').read_text(encoding='utf-8'))['feeds']

    def read(feed):
        try:
            parsed = feedparser.parse(fetch(feed['url']))
        except Exception:
            return []
        rows = []
        for entry in parsed.entries[:40]:
            date = entry.get('published_parsed') or entry.get('updated_parsed')
            title, url = entry.get('title', ''), entry.get('link', '')
            if not date or not url or blocked(title):
                continue
            published = datetime.fromtimestamp(calendar.timegm(date), KST)
            if cutoff <= published <= now() + timedelta(minutes=10):
                rows.append(dict(name=feed['name'], title=title, url=url, lean=feed.get('lean'), published=published.isoformat(),
                                 weight=feed.get('weight', .5), body=re.sub(r'<[^>]+>', ' ', entry.get('summary', ''))[:800]))
        return rows

    with ThreadPoolExecutor(max_workers=6) as pool:
        return list({row['url']: row for group in pool.map(read, feeds) for row in group}.values())


def article_text(url):
    """The readable text of an article, or '' when the page cannot be read or is too short to quote from."""
    import trafilatura
    from .research import blocked, fetch
    try:
        body = trafilatura.extract(fetch(url), include_comments=False) or ''
    except Exception:
        return ''
    return '' if len(body) < 400 or blocked(body) else body[:18000]


def viewpoint_stories(articles=None):
    """The facts / progressive / conservative stories of today's two-readings video, or None: then the briefing is built.

    `articles` (full-text rows) is for callers that already hold them; by default the day's headlines are read from
    every feed and only the chosen event's pages are fetched (research.collect() would hand this format almost no
    progressive or conservative article, see viewpoints.event_candidates). Nothing here may cost the day its video, so
    every failure is a fallback to the briefing, never an error.
    """
    try:
        shorts = recent_shorts(ROOT/'data/topic_history.json', now())
        found = pick(articles, shorts) if articles is not None else find_event(shorts, headline_rows(), article_text)
    except Exception as exc:
        print(f'Two-readings format unavailable ({type(exc).__name__}: {exc}); building the briefing', flush=True)
        return None
    if not found:
        print('No event has wire, progressive-leaning and conservative-leaning coverage; building the briefing', flush=True)
        return None
    found['stories'][0].update(topic=found['topic'], linked_shorts=found['shorts'])
    print(f"Two-readings format: {found['topic']} ({len(found['shorts'])} related shorts)", flush=True)
    return found['stories']


def two_readings_allowed(key, day, relaxed):
    """The two-readings video gets one try a day: a manual run, or the first scheduled attempt, at the normal bar.

    Never a retry: a retry resumes the failed run's draft, so a format that failed once fails the same way again and
    spends the rest of the day (12-13: two retries died in 0.2 s on the draft the first attempt left). Never the
    last-chance bar: it publishes whatever its style score, and a script that puts a claim on the wrong side is not a
    style problem. The briefing is built instead.
    """
    return not relaxed and (not key or key == 'generation-' + day)


def briefing_date(hook, date, insert=True):
    """The hook with the briefing date (`date` like '2026년 12월 14일') stated; `insert=False` only corrects a wrong one.

    The writer sometimes copies the prompt's example date ("2026년 12월 01일 브리핑입니다") or leaves the date out, and a
    last-chance attempt may delete the sentence that carried it; validate() then refuses the whole script. The date is
    known, so it is put right here rather than asked for again.
    """
    year, month, day = (int(n) for n in re.findall(r'\d+', date))
    if re.search(fr'(?<!\d){year}년\s*0?{month}월\s*0?{day}일', hook):
        return hook
    wrong = re.compile(r'(?<!\d)20\d{2}년\s*\d{1,2}월\s*\d{1,2}일(?=\s*브리핑)')
    if wrong.search(hook):
        return wrong.sub(date, hook, count=1)
    if not insert:
        return hook
    sentence = f'오늘은 {date} 브리핑입니다.'
    first = re.search(r'[.!?](?:\s|$)', hook)
    if not first:
        return f'{hook.rstrip()} {sentence}'.strip()
    return f'{hook[:first.end()].rstrip()} {sentence} {hook[first.end():].lstrip()}'.rstrip()


def narration(text):
    """Narration as plain text: no markdown emphasis, heading lines or backticks, one space between words.

    2026-12-09: a rewrite came back with the question and the closing line wrapped in **bold**. The sentence no
    longer ended in "?", so the reviewer found no question in the issue (editorial_ok False) although every fact
    check had passed. The same asterisks would have been read aloud and printed on the video.
    """
    text = re.sub(r'(\*\*|__)(.+?)\1', r'\2', str(text), flags=re.S)
    text = re.sub(r'^#+.*\n?', '', text, flags=re.M).replace('**', '').replace('`', '')
    return re.sub(r'[ \t]+', ' ', text).strip()


def attempt_key(ledger, day):
    """Reservation key for a scheduled attempt: the first unused of generation-, retry-, retry2- (see gate.py).

    The workflow gate lets a later slot run only after a failed run, and a continuation reuses the cached reviews,
    so a day stays inside the Groq allowance. When all three keys exist there is nothing left to reserve.
    """
    from .gate import ATTEMPTS
    for prefix in ATTEMPTS:
        if not ledger.get(prefix+day):
            return prefix+day
    raise RuntimeError(f'All daily attempts for {day} are already used')


def looked_at(writer, relaxed, text, sources, **kwargs):
    """review(); a last-chance attempt whose reviewer cannot ground its findings gets the safety-only check instead of dying."""
    try:
        return review(writer, text, sources, **kwargs)
    except RuntimeError as exc:
        if not relaxed or UNGROUNDED not in str(exc):
            raise
        return safety_review(writer, text, sources, kind=kwargs.get('kind', 'script'))


def is_relaxed(key, current, override=''):
    """True for an attempt that must publish whatever its style score: the second and third attempt of a day, any
    attempt started at 20:00 KST or later (the day is nearly gone), or a manual run that asks for it."""
    return str(override).lower() == 'true' or key.startswith(('retry-', 'retry2-')) or current.hour >= 20


def title_source(stories):
    """The text a title may draw its numbers and quotations from: the first issue; in the two-readings format all three
    stories, because the quotation that makes the title may come from either side's outlet."""
    if is_viewpoints(stories):
        return '\n\n'.join(evidence(s, budget=1500) for s in stories)
    return evidence(stories[0], budget=3000)


def write_titles(writer, stories, day):
    """Vetted creative title candidates for the video, best first: {'accepted', 'rejected', 'pattern'}.

    Never raises for a model that cannot answer (no budget, not JSON): the caller falls back to the plain title.
    """
    viewpoints = is_viewpoints(stories)
    source = title_source(stories)
    headlines = [s['headline'] for s in stories]
    recent = recent_titles(ROOT/'longform_system/state/uploads')
    pattern = '대비형' if viewpoints else preferred_pattern(day)          # the contrast frame fits two readings of one event
    try:
        answer = writer.json(title_request(headlines, source, pattern, recent, day.strftime('%Y년 %m월 %d일'),
                                           **(dict(viewpoints=True) if viewpoints else {})), 1500)
    except (RuntimeError, ValueError) as exc:
        return dict(accepted=[], rejected=[], pattern=pattern, error=str(exc)[:160])
    return dict(vet_titles(answer, source, headlines, recent, pattern), pattern=pattern)


def choose_title(writer, stories, plain, out_dir, relaxed=False):
    """(title, its review): the first vetted creative title that passes the title review, else the plain one.

    At most two creative candidates are reviewed (each review is a model call). A plain title that cannot be reviewed
    (no budget left) is used on a last-chance attempt, never on a normal one.
    """
    bar = relaxed_accepted if relaxed else accepted
    source = title_source(stories)
    ideas = write_titles(writer, stories, now().date())
    tried, chosen = [], None
    for title in ideas['accepted'][:2]:
        try:
            report = looked_at(writer, relaxed, title, source, kind='title')
        except RuntimeError as exc:
            tried.append(dict(title=title, error=str(exc)[:160]))
            break
        tried.append(dict(title=title, accepted=bool(bar(report)), report=report))
        if bar(report):
            chosen = (title, report)
            break
    save(out_dir/'title-candidates.json', dict(ideas, tried=tried, plain=plain))
    if chosen:
        return chosen
    try:
        report = looked_at(writer, relaxed, plain, source, kind='title')
    except RuntimeError:
        if not relaxed:
            raise
        report = dict(safety_ok=True, unreviewed='no model budget for the title review; plain headline title')
    if not bar(report):
        raise RuntimeError('Title failed review')
    return plain, report


def flagged_sentences(sentence_list, report):
    """{1-based sentence number: [reasons]} for every sentence a finding's script_quote points at."""
    found = {}
    findings = report.get('findings') if isinstance(report, dict) and isinstance(report.get('findings'), list) else []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        quote = ' '.join(unlabeled(finding.get('script_quote') or '').split())
        if len(quote) < 4:
            continue
        for number, sentence in enumerate(sentence_list, 1):
            flat = ' '.join(sentence.split())
            if quote in flat or flat in quote:           # the quote is part of the sentence, or spans it whole
                found.setdefault(number, []).append(str(finding.get('reason') or '').strip())
    return found


def surgical_repair(writer, parts, report, source, date, rules):
    """Rewrite ONLY the sentences the reviewer named; every other sentence is kept word for word.

    Returns the new parts (a list shaped like `parts`), or None when the caller should rewrite the whole text:
    no sentence could be pinned down, too much is wrong for a patch, or the answer was not usable.

    2026-12-09: a whole-section repair fixed the one named sentence and wrote two new unsupported ones (a score of
    90 became 85). The reviewer's finding names a sentence, so the repair changes that sentence and nothing else.
    """
    groups = [sentences(part) for part in parts]
    everything = [sentence for group in groups for sentence in group]
    named = flagged_sentences(everything, report)
    if not named or len(named) > max(6, len(everything) // 2):
        return None
    item = report.get('editorial') if isinstance(report.get('editorial'), dict) else {}
    roles = {}
    for label, key in (('물음', 'question_sentence'), ('설명', 'explanation_sentence'), ('답', 'payoff_sentence')):
        if type(item.get(key)) is int and item[key] in named:
            roles[item[key]] = label
    listing = '\n'.join(f"[{n}] {sentence}{'  ← 다시 쓸 문장' if n in named else ''}" for n, sentence in enumerate(everything, 1))
    why = '\n'.join(f"[{n}] " + ' / '.join(reason for reason in reasons if reason) for n, reasons in sorted(named.items()))
    protected = ', '.join(f'[{n}]={label}' for n, label in sorted(roles.items())) or '없음'
    answer = writer.json(f'''기준일 {date}. 아래 대본은 원문과 대조한 검수에서 일부 문장이 지적됐다.
'← 다시 쓸 문장'이 붙은 문장만 새로 쓰고, 나머지 문장은 한 글자도 바꾸지 마라.
지적 사유:\n{why}
규칙: 새 문장은 아래 원문에 적힌 사실만으로 쓴다. 원문에 없는 이유·효과·의도·전망·평가·날짜·발언·입장을 보태지 마라.
지적된 문장 하나를 문장 하나로 바꾼다. 원문에 근거가 없어 쓸 수 없으면 빈 문자열 ""로 삭제한다.
다만 역할 문장({protected})은 삭제하지 말고 같은 역할로 원문 사실만 써서 다시 쓴다.
'정리하면' 문장은 앞 문장에서 확인된 사실만 되풀이한다(전망·평가 금지).
{rules}
JSON 형식: {{"문장 번호": "새 문장"}} (다시 쓸 문장 번호만 포함)
원문:\n{source}
대본:\n{listing}''', 1500)
    replacements = {}
    for number in named:
        value = answer.get(str(number)) if isinstance(answer, dict) else None
        if not isinstance(value, str) or (not value.strip() and number in roles):
            return None
        replacements[number] = narration(value)
    rebuilt, number = [], 0
    for group in groups:
        kept = []
        for sentence in group:
            number += 1
            kept.append(replacements.get(number, sentence))
        rebuilt.append(' '.join(sentence for sentence in kept if sentence))
    return rebuilt


def prune(parts, report):
    """The parts with every sentence the reviewer named DELETED (never rewritten, so nothing new can be wrong).

    None when no sentence can be pinned down or a part would be left empty.
    """
    groups = [sentences(part) for part in parts]
    named = flagged_sentences([sentence for group in groups for sentence in group], report)
    if not named:
        return None
    rebuilt, number = [], 0
    for group in groups:
        kept = []
        for sentence in group:
            number += 1
            if number not in named:
                kept.append(sentence)
        if not kept:
            return None
        rebuilt.append(' '.join(kept))
    return rebuilt


def generate(writer, stories, out, existing=None, relaxed=False):
    """The script and its four reviews. `relaxed` is the last-chance bar (see is_relaxed): after the normal repair, the
    sentences the reviewer still names are deleted, and only the safety flag has to hold."""
    drafts, reports = ['']*7, []
    bar = relaxed_accepted if relaxed else accepted
    mode = 'viewpoints' if is_viewpoints(stories) else 'brief'          # the two-readings format (see viewpoints.py)
    extra = dict(mode='viewpoints') if mode == 'viewpoints' else {}

    def direction(index):
        return editorial_direction(index, mode)
    date = now().strftime('%Y년 %m월 %d일')
    preflight_repairs, dates_dropped = [], []
    def scrubbed(text, source, index):
        """Issue sections may only carry dates the article supports; the briefing date is not an event date.

        Every 핵심 section of the four failed days (11/28-12/01) opened with the briefing date, one day after
        the events, and the reviewer caught it once. A wrong date is dropped (never replaced by a guess) and
        recorded in <script>.dates.json.
        """
        cleaned, dropped = scrub_dates(narration(text), source)
        if dropped:
            dates_dropped.append(dict(section=SECTIONS[index][1], dropped=dropped, supported=describe_dates(source)))
            save(out.with_suffix('.dates.json'), dates_dropped)
        return cleaned
    def claims(text, source, index):
        validate_claims(text, source)
        if mode == 'viewpoints':
            mislabeled_outlets(text, stories)
        if 2 <= index <= 4:
            left = unsupported_dates(text, source)
            if left:
                raise RuntimeError(f"Unsupported date: {', '.join(left)} (원문으로 확인되는 날짜: "
                                   f"{describe_dates(source)}. 브리핑 기준일은 사건일이 아니다)")
    def checked(text, index):
        text = narration(text)
        selected = [stories[index-2]] if 2 <= index <= 4 else stories
        source = '\n'.join(evidence(s, budget=1600 if len(selected)>1 else 4000) for s in selected)
        if 2 <= index <= 4:
            text = scrubbed(text, source, index)
        try:
            claims(text, source, index)
            return text
        except RuntimeError as exc:
            if len(preflight_repairs) >= 1:
                raise
            entry = dict(section=SECTIONS[index][1], error=str(exc), original=text)
            preflight_repairs.append(entry)
            save(out.with_suffix('.preflight.json'), preflight_repairs)
            revised = writer.ask(f'''기준일 {date}. 아래 대본의 기계 검사 오류: {exc}
원문으로 확인할 수 있는 내용만으로 해당 오류를 수정하라. 연도를 임의로 올해로 치환하지 마라.
사건일을 확인할 수 없으면 날짜 단정을 제거하라. 주장·반론·분량과 완결된 존댓말은 유지.
내레이션만 반환. 원문:\n{source}\n대본:\n{text}''', 3200)
            if 2 <= index <= 4:
                revised = scrubbed(revised, source, index)
            claims(revised, source, index)
            entry['revised'] = revised
            save(out.with_suffix('.preflight.json'), preflight_repairs)
            return revised
    def trimmed(indices, report, rereview):
        """Last-chance attempts only: delete what the reviewer names and review again, twice at most.

        Deleting cannot add a claim, and the review already read every sentence that is left. When the second look
        cannot be had (no model budget, a reviewer that fails) the earlier review stands, marked as unreviewed.
        """
        for _ in range(2):
            if accepted(report):
                break
            patched = prune([drafts[i] for i in indices], report)
            if not patched:
                break
            for i, text in zip(indices, patched):
                drafts[i] = text
            out.write_text(assemble(), encoding='utf-8')
            try:
                report = dict(rereview(), trimmed=True)
            except RuntimeError as exc:
                return dict(report, trimmed=True, unreviewed_after_trim=str(exc)[:160])
        return report
    if existing:
        drafts = []
        for section in re.split(r'(?m)^## .*\n', existing)[1:]:
            drafts.append(re.sub(r'(?m)^\[화면 출처.*$', '', section).replace('[SHORTS_HOOK]', '').strip())
        if len(drafts) != 7:
            raise RuntimeError('Resume artifact has invalid sections')
    for index in GENERATION_ORDER:
        stamp,label,budget = SECTIONS[index]
        if existing:
            break
        source = evidence(stories[index-2]) if 2 <= index <= 4 else '\n'.join(
            f"{s['headline']}\n원문 근거: {evidence(s,budget=1200)}\n참고 대본(독립 근거 아님): {drafts[j+2]}"
            for j,s in enumerate(stories))
        issue = 2 <= index <= 4
        # An issue section is never told the briefing date: given it, the model wrote it as the event date.
        today = '' if issue else f'기준일 {date}, '
        if index == 0:
            section_rule = (f"훅이면 '{date}'를 반드시 포함하되 사건일이 아니라 브리핑 기준일로 쓴다. "
                            + ("같은 사건을 진보 성향 매체와 보수 성향 매체가 어떻게 다르게 다뤘는지 묻는 물음 한 문장으로 시작."
                               if mode == 'viewpoints' else "가장 중요한 이슈를 묻는 물음 한 문장으로 시작."))
        elif issue:
            section_rule = ("핵심 구간이면 첫 문장을 쇼츠로 추출해도 이해되도록 작성.\n"
                            f"자료에서 확인되는 날짜: {describe_dates(source)}. 'N월 N일'은 이 목록의 날짜만 쓰고 사건일과 보도일을 "
                            "구분하라. 브리핑 제작일은 사건일이 아니므로 쓰지 마라. 목록에 없거나 불확실하면 날짜 대신 "
                            "'이날', '앞서'로 쓰고, 문장을 날짜로 시작하지 마라.")
        else:
            section_rule = ''
        structure, stance, recap = PROMPT_LINES[mode]
        if mode == 'viewpoints':
            stance = stance + '\n' + lean_note(stories)
        prompt = f'''오늘의엔터 정치 브리핑. {today}한국시간. 자료에 나온 사건 발생일과
기사 발행일을 구분하고, 이전 날짜의 일을 오늘 발생한 것처럼 말하지 마라.
본문에 '오늘(22일)'이라고 있으면 사건일은 22일이다. RSS 발행일 23일로 대체 금지.
발생일이 불명확하면 '해당 보도에 따르면'이라고 표현하고 날짜를 추측하지 마라.
{structure}
지금은 '{label}' 본문만 공백 기준 {budget}어절(±5어절)로 작성.
40~60대가 이해할 수 있는 완결된 존댓말 한국어 문장(~합니다/~했습니다).
출력은 내레이션만, 제목/마크다운/메모 금지. 모든 구간에서 기준일을 반복하지 마라.
{stance}
기관명은 원문 그대로. 유엔사는 유엔군사령부이며 유엔 사무국으로 바꾸지 마라.
해외 자료는 교차 확인 후보이지 같은 사건이라는 확정이나 독립 검증의 증명이 아니다.
동일 사건인지 원문 인물·행동·날짜로 확인하고, 다른 사건이면 사용하지 마라.
정부·국제기구 발표는 해당 기관의 입장으로 귀속한다. 서로 충돌하는 보도는 차이를 밝혀라.
영문 may/could/alleged/planned 및 부정문을 번역하면서 확정적 사실로 바꾸지 마라.
미래 결과를 단정하지 말 것. 분량을 위해 반복하거나 사실을 보태지 말 것.
원문에 '최초'라고 확인되지 않으면 최초/처음이라고 확대 해석하지 마라.
정책의 세 가지 방향 등 항목을 요약할 때 원문의 항목과 정확히 대응시켜라.
{section_rule}
{recap}
자료:\n{source}'''
        prompt += '\n'+direction(index)
        if 2 <= index <= 4 and any(drafts[2:index]):
            prompt += '\n앞 이슈에서 이미 설명한 내용(사실 근거가 아닌 중복 방지용):\n'+'\n'.join(drafts[2:index])[:900]
        text = writer.ask(prompt, 3200)
        text = narration(text)
        drafts[index] = checked(text, index)
        out.with_suffix('.draft.md').write_text('\n\n'.join(drafts), encoding='utf-8')
        print(f'Section {label}: {len(text.split())} words', flush=True)
    # Repair only the section responsible for an out-of-band total. Always
    # retain original evidence and re-review the final assembled narration.
    def fit_length(allowed=range(7)):
        """Rewrite one section at a time until the total is 460-560 words; True when a section changed.

        2026-12-02: every review passed, then the framing repair came back with 21/41/40/33 words for the four
        framing sections (budget 34/51/85/69) and validate() refused the 390-word script after 13 calls and 60k
        tokens. Once the issue sections have been reviewed only the framing sections may still change here, because
        the framing review that follows covers exactly those.
        """
        changed = False
        for attempt in range(3):
            total = sum(len(d.split()) for d in drafts)
            if 460 <= total <= 560:
                break
            deltas = [len(d.split())-SECTIONS[i][2] for i,d in enumerate(drafts)]
            i = (max if total > 560 else min)(allowed, key=lambda n: deltas[n])
            target = max(25, len(drafts[i].split()) + 510-total)
            source = evidence(stories[i-2]) if 2 <= i <= 4 else '\n'.join(evidence(s,budget=1600) for s in stories)
            revised = writer.ask(f'''기준일 {date}. 아래 '{SECTIONS[i][1]}' 대본의 분량만 조절하라.
현재 전체 {total}어절. 이 구간을 공백 기준 약 {target}어절로 {'줄여라' if total > 560 else '풀어 설명하라'}.
원문에 없는 사실/날짜/수치/전망을 추가하지 마라. 상대 입장과 주장 귀속 보존. 중복 반복 금지.
완결된 한국어 내레이션만 반환. 훅의 기준일은 보존.
{direction(i)}
근거:\n{source}\n기존 대본:\n{drafts[i]}''', 3200)
            candidate_total = total-len(drafts[i].split())+len(revised.split())
            if abs(candidate_total-510) < abs(total-510):
                drafts[i] = checked(revised, i)
                changed = True
        return changed
    # A resumed draft's issue sections were already reviewed and repaired (and may be shorter for it). Lengthening them
    # now would add unreviewed claims, so only the framing sections may change here; 2026-12-09: the rewrite of a
    # repaired issue came back with new sentences and a markdown-bold question.
    fit_length((0, 1, 5, 6) if existing else range(7))
    drafts[0] = briefing_date(drafts[0], date, insert=False)     # a copied example date is corrected before anyone reviews it
    def assemble():
        """The script text. A hook that does not state the briefing date gets a sentence here, never in the drafts the
        reviewers number their findings by."""
        parts = []
        for i, ((stamp,label,_), body) in enumerate(zip(SECTIONS,drafts)):
            if i == 0:
                body = briefing_date(body, date)
            if 2 <= i <= 4:
                body = '[SHORTS_HOOK] ' + body
                s = stories[i-2]['sources'][0]
                body += f"\n[화면 출처 텍스트: {s['name']} | {s['published'][:10]} | {s['url']}]"
            parts.append(f'## {stamp} | {label}\n{body}')
        return '\n\n'.join(parts)
    script = assemble()
    out.write_text(script, encoding='utf-8')
    for i, body in enumerate(drafts):
        drafts[i] = checked(body, i)
    script = assemble()
    out.write_text(script, encoding='utf-8')
    validate(script, stories, relaxed)
    for i, story in enumerate(stories):
        report = looked_at(writer, relaxed, drafts[i+2], evidence(story),source_bundle=story)
        save(out.with_suffix(f'.issue-{i+1}-initial.json'), report)
        if not accepted(report):
            patched = surgical_repair(writer, [drafts[i+2]], report, evidence(story), date, direction(i+2))
            drafts[i+2] = scrubbed(patched[0], evidence(story), i+2) if patched else scrubbed(writer.ask(f'''기준일 {date}. 원문과 대조한 편집 검수에서 아래 오류가 발견됐다.
{json.dumps(report,ensure_ascii=False)}
지적을 전부 수정하라. 원문에 없는 확정적 인과관계·전망·반론을 없애고, 불확실한 사실은
누구의 추정인지 귀속해라. 기관명은 원문 그대로 쓰고 유엔사와 유엔 사무국을 혼동하지 마라.
고칠 곳은 지적된 문장(findings의 script_quote)이다. 지적되지 않은 문장은 그대로 둬라.
원문에 근거가 없는 문장은 삭제하거나 원문이 밝힌 사실로 바꿔라. 새 이유·전망·날짜·발언·입장을 보태지 마라.
분량이 모자라면 확인된 사실을 더 쉬운 말로 풀어라(그 문장이 물음·설명·답 역할이면 역할은 남겨라).
기사 발행일과 사건 발생일을 구분. 예정인 연설을 이미 완료했다고 쓰지 마라.
자료에서 확인되는 날짜: {describe_dates(evidence(story))}. 'N월 N일'은 이 목록의 날짜만 쓰고 브리핑 기준일을 사건일로 쓰지 마라.
약 {len(drafts[i+2].split())}어절의 내레이션 본문만 반환.
{direction(i+2)}
원문:\n{evidence(story)}\n대본:\n{drafts[i+2]}''', 3200), evidence(story), i+2)
            out.write_text(assemble(), encoding='utf-8')
            report = looked_at(writer, relaxed, drafts[i+2], evidence(story),source_bundle=story)
        if relaxed:
            report = trimmed([i+2], report, lambda: looked_at(writer, relaxed, drafts[i+2], evidence(story), source_bundle=story))
        reports.append(report)
        save(out.with_suffix('.quality.json'), reports)
        if not bar(report):
            raise RuntimeError(f'Issue {i+1} failed {"safety" if relaxed else "95-point"} review: {report}')
        from .international import record_event_reviews
        record_event_reviews(story,report)
    indices = (0,1,5,6)
    if fit_length(indices):
        out.write_text(assemble(), encoding='utf-8')
    frame = '\n'.join(f'[{SECTIONS[i][1]}]\n{drafts[i]}' for i in indices)
    # The frame sections restate what the three verified issue drafts say (they were written from them), but those
    # drafts were checked against 4,000 characters of each article and the frame review sees 1,600. 2026-12-01: it
    # scored the frame 42 because "미래대응기금" was not in the shortened text. The drafts count as evidence here.
    verified = '\n'.join(f'[이슈 {n+1}] {drafts[n+2]}' for n in range(3))
    frame_evidence = ('\n'.join(evidence(s,budget=1600) for s in stories)
                      + '\n\n전체 원문 검수를 통과한 이슈 대본(도입·맥락·시사점·요약이 이 내용을 되풀이하는 것은 근거로 인정):\n' + verified)
    report = looked_at(writer, relaxed, frame, frame_evidence,kind='framing', **extra)
    save(out.with_suffix('.framing-initial.json'), report)
    if not accepted(report):
        patched = surgical_repair(writer, [drafts[i] for i in indices], report, frame_evidence, date, direction(0))
        fixed = None if patched else writer.json(f'''기준일 {date}. 아래 검수 오류를 원문에 근거해서 모두 수정하라.
{json.dumps(report,ensure_ascii=False)}
기관명·사건 발생일 정확성, 주장 귀속, 아직 예정인 일의 시제를 확인.
훅에 기준일 유지. 요약에는 반드시 서로 다른 세 이슈 모두 포함.
분량(공백 기준 어절): {', '.join(f'{SECTIONS[i][1]} 현재 {len(drafts[i].split())}, 목표 {SECTIONS[i][2]}' for i in indices)}.
각 구간을 목표 어절 수(±10%)에 맞춰 쓰고, 수정하면서 분량을 줄이지 마라. 전체 분량이 460~560어절이어야 한다.
{direction(0)}
요약은 도입에서 던진 물음의 답을 빠짐없이 전달하라.
JSON 형식: {{"hook":"본문","context":"본문","implications":"본문","outro":"본문"}}
원문:\n{frame_evidence}\n대본:\n{frame}''', 3200)
        for k,(i,key) in enumerate(zip(indices,('hook','context','implications','outro'))):
            if patched:
                drafts[i] = patched[k]                           # surgical_repair already returns plain narration
                continue
            if not isinstance(fixed.get(key),str) or not fixed[key].strip():
                raise RuntimeError('Invalid framing revision')
            drafts[i] = narration(fixed[key])
        fit_length(indices)
        out.write_text(assemble(), encoding='utf-8')
        frame = '\n'.join(f'[{SECTIONS[i][1]}]\n{drafts[i]}' for i in indices)
        report = looked_at(writer, relaxed, frame, frame_evidence,kind='framing', **extra)
    if relaxed:
        def frame_review():
            text = '\n'.join(f'[{SECTIONS[i][1]}]\n{drafts[i]}' for i in indices)
            return looked_at(writer, relaxed, text, frame_evidence, kind='framing', **extra)
        report = trimmed(list(indices), report, frame_review)
    reports.append(report)
    save(out.with_suffix('.quality.json'), reports)
    if not bar(report):
        raise RuntimeError(f'Framing failed {"safety" if relaxed else "95-point"} review: {report}')
    script = assemble()
    out.write_text(script, encoding='utf-8')
    validate(script, stories, relaxed)
    return script, reports


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--publish', action='store_true')
    ap.add_argument('--output-dir', type=Path, default=ROOT/'longform_output')
    ap.add_argument('--resume-dir', type=Path)
    args = ap.parse_args()
    from .fish_audio import validate_config
    validate_config()  # Stop before news/LLM spending if voice settings are incomplete.
    args.output_dir.mkdir(parents=True, exist_ok=True)
    day = now().date().isoformat()
    if args.publish:
        from .ledger import Ledger, episode_key
        if Ledger().get(episode_key(day)):
            print('Daily episode already reserved or uploaded. Skip.', flush=True)
            return
    # Which attempt this is decides the format, so it is known before anything is fetched (see two_readings_allowed).
    key, ledger = '', None
    if os.environ.get('GITHUB_EVENT_NAME') == 'schedule':
        from .ledger import Ledger
        ledger = Ledger()
        key = attempt_key(ledger, day)
    relaxed = is_relaxed(key, now(), os.environ.get('LONGFORM_RELAXED', ''))
    two_readings = two_readings_allowed(key, day, relaxed)
    existing = None
    if args.resume_dir:
        source_path = args.resume_dir/'sources.json'
        draft_path = args.resume_dir/f'{day}.script.md'
        if not draft_path.exists():
            raise RuntimeError('Resume draft not from today')
        stories = json.loads(source_path.read_text(encoding='utf-8'))
        existing = draft_path.read_text(encoding='utf-8')
        # Explicit editorial errata apply only to this exact draft. They never
        # bypass regeneration of all quality reports or affect future scripts.
        errata_path = ROOT/'longform_system/editorial_corrections'/f'{day}.json'
        if errata_path.exists():
            errata = json.loads(errata_path.read_text(encoding='utf-8'))
            if errata['draft_sha256'] == digest_file(draft_path):
                existing = existing.replace('\u202f', ' ')
                for old, new in errata['replacements']:
                    if existing.count(old) != 1:
                        raise RuntimeError('Editorial correction target is not unique')
                    existing = existing.replace(old, new)
                save(args.output_dir/'editorial-corrections-applied.json', errata)
                print('Applied source-checked editorial corrections; full re-review still required', flush=True)
        if is_viewpoints(stories) and not two_readings:
            print('A two-readings draft is not resumed in a retry or a last-chance attempt; building the briefing', flush=True)
            stories = existing = args.resume_dir = None
    if not args.resume_dir:
        stories = None
        if two_readings and format_for(now().date(), os.environ.get('LONGFORM_FORMAT', '')) == 'viewpoints':
            stories = viewpoint_stories()
        if not stories:
            articles = collect()
            stories = select(articles)
            from .international import enrich
            stories = enrich(stories,args.output_dir,current=now())
    save(args.output_dir/'sources.json', stories)
    if args.resume_dir:
        cached = args.resume_dir/'llm-cache.json'
        if cached.exists() and cached.resolve() != (args.output_dir/'llm-cache.json').resolve():
            shutil.copyfile(cached, args.output_dir/'llm-cache.json')
    # One costly automatic attempt per day. Quality/quota failures require
    # diagnosis and an explicit manual resume, never another blind full rebuild.
    if ledger:
        ledger.reserve(key, digest_file(args.output_dir/'sources.json'))
    print(f'Attempt {key or "manual"}: {"last-chance bar (safety only)" if relaxed else "full 95-point bar"}', flush=True)
    writer = Writer(args.output_dir)
    script_path = args.output_dir/f'{day}.script.md'
    script, reports = generate(writer, stories, script_path, existing, relaxed)
    save(args.output_dir/'sources.json',stories)
    package = build_title_package({'theme':stories[0]['headline'], 'chapters':stories})
    viewpoints = is_viewpoints(stories)
    if viewpoints:                       # the plain title must say what this video is, not wear the briefing's frame
        package = replace(package, title=plain_title(stories[0].get('topic') or stories[0]['headline']))
    title, title_review = choose_title(writer, stories, package.title, args.output_dir, relaxed)
    package = replace(package, title=title)
    save(args.output_dir/'title-package.json', package.to_dict())
    save(args.output_dir/'title-review.json', title_review)
    from .media_collect import collect as collect_media
    from .renderer import clean_script
    media_collection = collect_media(stories,clean_script(script_path),args.output_dir)
    print(f"Event media: selected={media_collection.get('selected',0)}, "
          f"status={media_collection['status']}; details in media-collection.json",flush=True)
    video = args.output_dir/f'{day}.mp4'
    manifest = render(script_path, video, ROOT/'assets/fonts/DoHyeon-Regular.ttf', 'ko-KR-SunHiNeural')
    from .visuals import credits
    media_report = check_media(video)
    save(video.with_suffix('.media.json'), media_report)
    low, high = (180, 420) if relaxed else (240, 360)
    if not low <= manifest['duration_s'] <= high:
        raise RuntimeError(f"Duration outside {low//60}–{high//60} minutes: {manifest['duration_s']}")
    def full_description(with_sources):
        opening = (description_head(stories, stories[0].get('linked_shorts') or [], with_sources) + '\n\n') if viewpoints else ''
        return f'기준일: {day} (한국시간)\n'+opening+package.description+credits(manifest['scenes'])
    description = full_description(True)
    if len(description.encode('utf-8')) > 4800:         # the upload refuses 4,900 bytes; the labelled list is the part to drop
        description = full_description(False)
    meta = dict(title=package.title, description=description,
                format='viewpoints' if viewpoints else 'brief', topic=stories[0].get('topic') or stories[0]['headline'],
                tags=package.tags, privacy_status='public', category_id='25', date=day, relaxed_attempt=relaxed,
                sources=stories, render=manifest, quality=reports, title_review=title_review,
                video_sha256=digest_file(video), media_check=media_report,
                usage={'calls':writer.calls,'tokens':writer.tokens})
    save(video.with_suffix('.meta.json'), meta)
    if args.publish:
        from .youtube_upload import upload
        result = upload(video, meta)
        save(args.output_dir/'published.json', result)
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
