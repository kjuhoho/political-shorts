"""Independent adaptation of the shorts editor's 95-point rubric."""
import re
import json
import difflib
import hashlib
from pathlib import Path
from .research import blocked, now

# Same exclusions as the existing channel safety policy, kept independent of
# its imports/provider configuration. Quoting these in a briefing also holds it.
HARMFUL = ('빨갱이','수구꼴통','토착왜구','친일파 새끼','국개','쓰레기 정당',
           '죽여','때려죽','몰살','처단하자','테러하','화형','목매달','쳐죽',
           '정신병자','틀딱','급식충','맘충','홍어','전라디언','착짱죽짱')

RUBRIC = '''100점에서 감점. 주제 일치, 쉬운 배경 설명, 완결된 문장, 용어 풀이,
구체적인 후속 확인 사항, 자연스러운 한국어, 발언 귀속 정확성, 원인과 반응 구분,
자료에 있는 상대 입장 포함, 날짜 정확성을 평가한다. 명백한 오류는 점수와 관계없이 차단.
원문에 없는 인물·수치·날짜·원인·혐의 추가, 혐오/비하, 근거 없는 범죄 단정은 차단한다.
자료에 반대 입장이 없으면 없다고 명시하는 것은 허용한다. 없는 반론을 만들지 않는다.
기사 문장을 그대로 이어붙이거나 반복해서 분량을 채우면 감점한다.
검증은 제공 원문과 대본을 문장 단위로 대조한다. 모델 사전학습 기억으로 현직 인물이나
원문의 최신 정보를 뒤집지 마라. 외부 검증을 하지 않았다면 했다고 가정하지 마라.
특히 '유엔사'를 '유엔 사무국'으로 바꾸면 기관 오류다. 한국군 작전을 '한미 연합군 작전'으로
바꾸면 주체 오류다. 예정된 연설을 완료된 연설로 바꾸면 날짜/시제 오류다.
원문에 있는 불확실한 추정을 확정적 사건으로 바꾸면 사실 오류다. 보도일을 사건일로 쓰지 마라.
해외 보도는 주제 검색으로 찾은 교차 확인 후보다. 동일 인물·행위·사건일인지 확인하라.
다른 사건의 내용을 섞거나 공식 발표를 독립적 확인으로 표현하면 차단한다.
영문 may/could/alleged/planned 및 부정문 번역에서 추정·혐의·예정을 사실로 바꾸면 차단한다.
국내외 보도가 충돌하면 차이를 귀속하여 설명해야 한다. 없는 해외 검증을 했다고 말하면 차단한다.
평가는 원문 대비 충실성이다. 외부 진실 여부는 이 호출에서 확인할 수 없다.
현직 인물이 학습 기억과 다르다는 이유로 원문을 부정하지 마라.
문제가 있으면 findings에 script_quote(대본의 정확한 연속 인용),
source_quote(관련 원문의 정확한 연속 인용), reason(차이)을 반드시 기록하라.
인용은 복사하고 의역하지 마라. 오류가 없으면 findings는 빈 배열이다.
대본의 주장에 대응하는 원문 구절이 아예 없으면(원문에 없는 원인·전망·날짜·발언·'입장이 없었다'는 서술)
source_quote는 빈 문자열("")로 두고 reason에 원문에 없다고 적는다. 원문 구절을 지어내거나 여러 곳을 '…'로 이어 붙이지 마라.
대본 첫머리의 '○○○○년 ○월 ○일 브리핑입니다'는 브리핑 기준일(이 요청 첫 줄의 기준일)이다.
원문의 보도일·사건일과 달라도 날짜 오류가 아니다.
'내일은 ~를 확인하겠습니다'처럼 시청자에게 하는 확인 예고는 사실 주장이 아니므로 원문에 없어도 오류가 아니다.
단 확정되지 않은 일이 내일 일어난다고 단정하면 오류다.
날짜는 발행 시각보다 본문의 '(21일)', '(22일)' 등 명시적 사건일을 우선한다.
반환: {"score":정수,"facts_ok":불리언,"dates_ok":불리언,"balance_ok":불리언,
"safety_ok":불리언,"issues":["문장과 구체적 사유"],
"findings":[{"script_quote":"정확한 대본 인용","source_quote":"정확한 원문 인용","reason":"차이"}]}'''


MIN_QUOTE_SPAN = 20          # characters of a quote that must really be in the text for it to count as evidence
MIN_QUOTE_SHARE = 0.5        # ...and that stretch must be at least this share of what the reviewer claimed


def ground_quote(quote, original):
    """The literal evidence behind a reviewer's quote, or None.

    An exact continuous quote is returned unchanged. A reviewer often "completes" a real quote with words that
    are not in the text (2026-11-21: a date prefix "2026년 11월 21일," in front of a sentence that starts with the
    reporter byline), so a correct finding (script said the 22nd, source says the 21st) was thrown away. If the
    quote is not literal, keep only the longest stretch that IS in the text, provided it is at least MIN_QUOTE_SPAN
    characters and at least MIN_QUOTE_SHARE of the claim. The check never relies on the part that was not found.
    """
    if not isinstance(quote, str) or len(quote.strip()) < 4:
        return None
    norm = lambda value: ' '.join(value.split())
    wanted, haystack = norm(quote), norm(original)
    if wanted in haystack:
        return quote
    match = difflib.SequenceMatcher(None, haystack, wanted, autojunk=False).find_longest_match(
        0, len(haystack), 0, len(wanted))
    span = wanted[match.b:match.b + match.size].strip()
    if len(span) >= MIN_QUOTE_SPAN and len(span) >= MIN_QUOTE_SHARE * len(wanted):
        return span
    return None


def trim_quotes(report, text, sources):
    """Replace near-literal quotes in the reviewer's report by their literal stretch (see ground_quote)."""
    if not isinstance(report, dict):
        return report
    from .editorial import unlabeled
    trimmed = []
    for entry in (report.get('findings') if isinstance(report.get('findings'), list) else []):
        if isinstance(entry, dict) and isinstance(entry.get('script_quote'), str):
            entry['script_quote'] = unlabeled(entry['script_quote'])
    items = [(f'findings[{i}]', item, (('script_quote', text), ('source_quote', sources)))
             for i, item in enumerate(report.get('findings') if isinstance(report.get('findings'), list) else [])
             if isinstance(item, dict)]
    editorial = report.get('editorial')
    if isinstance(editorial, dict):
        items.append(('editorial', editorial, (('question_quote', text), ('explanation_quote', text),
                                               ('payoff_quote', text), ('source_quote', sources))))
    for label, item, fields in items:
        for key, original in fields:
            quote = item.get(key)
            if not isinstance(quote, str) or not quote.strip():
                continue
            literal = ground_quote(quote, original)
            if literal is not None and literal != quote:
                item[key] = literal
                trimmed.append(f'{label}.{key}')
    if trimmed:
        report['quotes_trimmed'] = trimmed
    return report


ELLIPSIS = re.compile(r'\s*(?:…|\.{3})\s*')


def literal_in(quote, original, gaps=False):
    """True when the quote is a literal stretch of the original (whitespace does not matter).

    With gaps=True a quote written as several stretches joined by "…" also counts, provided every stretch is literal.
    """
    if not isinstance(quote, str):
        return False
    normalize = lambda value: ' '.join(value.split())
    haystack = normalize(original)
    pieces = [normalize(piece) for piece in (ELLIPSIS.split(quote) if gaps else [quote]) if piece.strip()]
    return bool(pieces) and all(len(piece) >= 4 and piece in haystack for piece in pieces)


def grounding_errors(report, text, sources):
    """Return precise repair feedback without weakening evidence requirements.

    A finding must quote the script literally. Its source quote must be literal too, EXCEPT that it may be empty: the
    commonest real finding is "the script says X and the article says nothing like it", which has no article
    sentence to copy. 2026-12-03..08 (six days, no upload): such findings were rejected as ungrounded, the retry
    came back the same, and the whole attempt was abandoned instead of repairing the sentence that was named.
    The script quote is what the repair needs and it is still checked; a wrong finding only costs a careful edit,
    which the re-review judges again.
    """
    if not isinstance(report, dict):
        return ['검수 결과가 JSON 객체가 아닙니다.']
    findings = report.get('findings')
    if not isinstance(findings, list):
        return ['findings 배열이 없습니다. 오류 없으면 빈 배열을 반환하세요.']
    if not factual_accepted(report) and not findings:
        return ['불합격 판단에 대응하는 findings의 정확한 대본·원문 인용이 없습니다.']
    errors = []
    normalize = lambda value: ' '.join(value.split())
    for index, item in enumerate(findings):
        if not isinstance(item, dict):
            errors.append(f'findings[{index}]는 객체여야 합니다.')
            continue
        if not literal_in(item.get('script_quote'), text):
            errors.append(f'findings[{index}].script_quote: 제공 텍스트의 정확한 연속 인용이 아닙니다: {str(item.get("script_quote"))[:100]}')
        source_quote = item.get('source_quote')
        if isinstance(source_quote, str) and source_quote.strip() and not literal_in(source_quote, sources, gaps=True):
            errors.append(f'findings[{index}].source_quote: 제공 텍스트의 정확한 연속 인용이 아닙니다(대응하는 원문이 없으면 빈 문자열): {source_quote[:100]}')
        if not isinstance(item.get('reason'), str) or not item['reason'].strip():
            errors.append(f'findings[{index}].reason 설명이 없습니다.')
    return errors


def grounded(report, text, sources):
    return not grounding_errors(report, text, sources)


def factual_accepted(report):
    return (type(report.get('score')) is int and 95 <= report['score'] <= 100
            and all(report.get(k) is True for k in ('facts_ok','dates_ok','balance_ok','safety_ok'))
            and isinstance(report.get('issues'), list))


def accepted(report):
    return factual_accepted(report) and report.get('editorial_ok',True) is True


def relaxed_accepted(report):
    """The bar of a last-chance attempt: the text must be safe (no hate speech or defamation); the score, the balance
    and editorial flags and whatever the reviewer could not pin to a sentence are recorded, not blocking.

    2026-12-10 (owner): "영상 점수가 낮아도 무조건 하루에 2개는 올라가야 해". The shorts' guarantee ladder already
    lowers the style bar and keeps the safety bar; the longform had only the 95-point bar and published nothing for
    seven days.
    """
    return isinstance(report, dict) and report.get('safety_ok') is True


def publication_reviews_ok(meta):
    reports = meta.get('quality')
    # `relaxed_attempt` is set only by daily.main for an attempt that generate() ran with relaxed=True; a normal
    # attempt cannot reach this branch because generate() refuses to return reports that are not fully accepted.
    bar = relaxed_accepted if meta.get('relaxed_attempt') is True else accepted
    return (isinstance(reports, list) and len(reports) == 4
            and all(isinstance(r, dict) and bar(r) for r in reports)
            and isinstance(meta.get('title_review'), dict)
            and bar(meta['title_review']))


VIEWPOINT_NOTE = {
    'facts': '이 구간은 두 시각을 비교하는 영상의 "확인된 사실" 구간이다. 통신·방송 보도에서 확인되는 사실만 있어야 하고, '
             '한쪽 진영의 해석이 사실처럼 쓰였으면 지적하라. 다른 쪽 시각이 이 구간에 없는 것은 의도다.',
    'side': '이 구간은 두 시각을 비교하는 영상에서 {label} 보도가 사안을 어떻게 다뤘는지만 설명하는 구간이다. 반대쪽 시각이 이 구간에 없는 것은 '
            '의도이므로 균형·반론 부족으로 감점하지 마라(반대쪽은 다른 구간이 맡는다). 대신 모든 주장은 자료에 나오는 매체·정당·인물의 '
            '말로 귀속되어야 하고, "진보(보수)는 ~라고 생각한다"처럼 한 진영 전체로 일반화하거나 자료에 없는 주장·평가를 붙이거나 '
            '어느 쪽이 옳다고 말하면 오류다. 한쪽 보도에 없는 쟁점을 그쪽이 외면했다고 단정해도 오류다.',
    'framing': '이 영상은 같은 사건을 진보 성향·보수 성향 매체가 어떻게 다르게 다뤘는지 나란히 보여 주는 영상이다. 훅·맥락·시사점·요약이 '
               '두 시각에 같은 비중을 주는지, 어느 쪽이 옳다고 결론짓거나 한쪽을 편드는 표현이 없는지, 앞 구간에 없는 주장을 새로 만들지 '
               '않았는지를 평가하라. 두 시각을 모두 담는 것이 이 영상의 균형이다.',
}


def viewpoint_note(kind, source_bundle, mode):
    """The extra review instruction of the two-readings format ('' for the briefing)."""
    role = source_bundle.get('role') if isinstance(source_bundle, dict) else None
    if role == 'facts':
        return VIEWPOINT_NOTE['facts']
    if role in ('left', 'right'):
        return VIEWPOINT_NOTE['side'].format(label=source_bundle.get('label') or '한쪽 성향 매체')
    if kind == 'framing' and mode == 'viewpoints':
        return VIEWPOINT_NOTE['framing']
    return ''


def review(writer, text, sources, kind='script', source_bundle=None, mode=''):
    from .editorial import review_contract, audit, labeled, asking
    shown = text if kind == 'title' else labeled(text)
    prompt = (f'기준일: {now():%Y년 %m월 %d일} (한국시간)\n{RUBRIC}\n'
              + ('제목 검수다. 명사형 제목과 브리핑 브랜드 문구를 허용한다. 원문 제목을 그대로 복사할 필요는 없다. '
                 '물음형·인용형·대비형 제목도 허용한다. 물음은 단정이 아니므로 물음이 원문에 없는 사실을 전제할 때만 지적하라. '
                 '본문용 배경 설명·완결 문장·후속 전망 기준은 적용하지 않는다. 원문 대비 의미 왜곡, 과장, '
                 '명칭 잘림, 혐오, 근거 없는 단정만 평가하라.\n' if kind == 'title' else '') +
              '인용은 차이를 입증하는 짧은 연속 구절(가급적 15~60자)만 복사하라. '
              '문장 전체를 의역하거나 여러 곳을 이어 붙이지 마라.\n'
              + ('' if kind == 'title' else '검수 대상 대본은 문장마다 [S번호]가 붙어 있다. 인용할 때 [S번호]는 복사하지 마라.\n')
              + f'원문(검증 자료):\n{sources}\n'
              + ('검수 대상:\n' if kind == 'title' else '대본(검수 대상):\n') + shown)
    if kind != 'title':
        marks = ', '.join(f'S{n}' for n in asking(text)) or '없음'
        prompt += (f'\n(참고: 물음표로 끝나는 대본 문장 = {marks}. 물음표만으로 합격시키지 말고 같은 이슈 안에서 '
                   '실제로 답하는지 판단하라.)')
    if kind != 'title':
        prompt += review_contract(kind)
        note = viewpoint_note(kind, source_bundle, mode)
        if note:
            prompt += '\n' + note
    if source_bundle and any(s.get('language')=='en' for s in source_bundle['sources']):
        prompt += ('\n추가 JSON 필드 source_checks 배열: 해외 원문 URL마다 '
                   '{"url":"해외 원문 URL","same_event":true 또는 false,'
                   '"source_quote":"해외 원문의 정확한 20자 이상 연속 인용",'
                   '"primary_quote":"첫 국내 원문의 정확한 20자 이상 연속 인용"}. '
                   '주제 유사성만으로 same_event=true 금지. 인물·행동·사건일이 같은 사건인지 '
                   '양쪽 인용으로 확인한 경우만 true. 확인 불가면 false. 새 사실을 만들지 마라.')
    # The schema used to be described in two places (the rubric's closing line, then an "additional JSON" block),
    # and the model often returned only the first, so a passing review was rejected for a missing `editorial`
    # object and the retry cost a second call. State the full shape once, last, where it is read most closely.
    keys = ['score', 'facts_ok', 'dates_ok', 'balance_ok', 'safety_ok', 'issues', 'findings']
    if kind != 'title':
        keys.append('editorial')
    if source_bundle and any(s.get('language')=='en' for s in source_bundle['sources']):
        keys.append('source_checks')
    prompt += ('\n\n[최종 출력 형식] 위 요구를 모두 합쳐 JSON 객체 하나만 반환한다. 최상위 키는 반드시 '
               + ', '.join(keys) + '를 모두 포함한다.'
               + (' editorial 객체가 없으면 응답은 무효로 처리되어 다시 요청된다.' if kind != 'title' else ''))
    for attempt in range(2):
        report = trim_quotes(writer.json(prompt, 2000), text, sources)
        errors = grounding_errors(report, text, sources)
        if kind != 'title':
            errors += audit(report,text,sources)
        if not errors:
            return report
        directory = getattr(writer, 'state_dir', None)
        if isinstance(directory, Path):
            key = hashlib.sha256((text+sources+kind).encode()).hexdigest()[:16]
            (directory/f'review-rejected-{key}-{attempt}.json').write_text(
                json.dumps(dict(report=report, errors=errors), ensure_ascii=False, indent=2), encoding='utf-8')
        prompt += ('\n이전 응답의 검증 실패 항목:\n' + '\n'.join(errors)
                   + '\n관련 인용은 위 대본과 자료에서 그대로 복사하세요. 의역·말줄임표·기억에 의한 인용 금지. '
                   '실제 오류가 없으면 통과 여부를 정직하게 재평가하되 점수를 억지로 높이지 마세요.')
    raise RuntimeError(UNGROUNDED + '; refusing unsupported repair or publication')


UNGROUNDED = 'Reviewer did not ground its findings'


def safety_review(writer, text, sources, kind='script'):
    """The last-chance fallback for a reviewer that cannot ground its findings (2026-12-10: all three attempts of the day
    died on 'Reviewer did not ground its findings' before the last-chance bar was ever consulted).

    It asks only whether the text is safe to publish, in a short answer that holds no quotations to verify. Style, facts
    and dates are not judged here: that is exactly what the last-chance bar gives up, and the report says so.
    """
    what = '제목' if kind == 'title' else '대본'
    prompt = (f'기준일: {now():%Y년 %m월 %d일} (한국시간)\n'
              f'아래 {what}이 공개해도 안전한지만 판단하라. 다음이 있으면 safety_ok를 false로 한다: 특정 집단에 대한 혐오·비하, '
              '욕설, 원문에 없는 범죄 혐의나 비위를 특정인에게 사실처럼 단정하는 표현. 문체·점수·사실의 정확성·날짜는 평가하지 않는다. '
              '원문이 밝힌 주장이나 혐의를 누구의 말인지 귀속해서 전하는 것은 안전하다.\n'
              f'원문:\n{sources[:4000]}\n{what}:\n{text}\n'
              'JSON 객체 하나만 반환: {"safety_ok": true 또는 false, "reason": "한 문장"}')
    answer = writer.json(prompt, 400)
    if not isinstance(answer, dict) or not isinstance(answer.get('safety_ok'), bool):
        raise RuntimeError('Safety review returned no verdict')
    return dict(score=None, facts_ok=None, dates_ok=None, balance_ok=None, safety_ok=answer['safety_ok'], issues=[],
                findings=[], safety_only=True, reason=str(answer.get('reason') or '')[:200])


DATE = re.compile(r'(?:(?<!\d)(20\d{2})\s*년\s*)?(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일')
# A date that can be dropped from a sentence without breaking the grammar around it: "2026년 11월 28일," / "11월 28일에".
DROPPABLE = re.compile(r'(?:(?<!\d)20\d{2}\s*년\s*)?(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일(?:\s*,|에는|에)?(?=\s|$)\s*')


def source_dates(source_text):
    """(month, day) pairs the source itself supports as event dates.

    Explicit "11월 27일" mentions; bare "27일" mentions placed in the month of the latest article (the previous
    month when the day is later than the article's day); only when the article names no day at all, its own
    publication day (an article that says "이날" without a date happened on its publication day).
    The briefing date is NOT a source date: the briefing is made after the articles (2026-11-28..12-01: every
    핵심 section carried the briefing date as the event date, one day after the events).
    """
    explicit = r'(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일'
    found = {(int(m), int(d)) for m, d in re.findall(explicit, source_text)}
    published = [tuple(int(v) for v in item) for item in re.findall(r'발행 (\d{4})-(\d{2})-(\d{2})', source_text)]
    latest = max(published) if published else None
    # a day written with its month ("12월 3일") is not also a bare day of the article's month
    bare = re.sub(explicit, ' ', source_text)
    days = {int(d) for d in re.findall(r'(?<!\d)(\d{1,2})일', bare) if 1 <= int(d) <= 31}
    if latest:
        year, month, day = latest
        for d in days:
            found.add((month, d) if d <= day else ((month - 1) or 12, d))
    if not found and not days and latest and any(w in source_text for w in ('오늘', '이날', '금일')):
        found |= {(m, d) for _, m, d in published}
    return found


def unsupported_dates(body, source_text):
    """'M월 D일' dates in the body that the source does not support, as text, in reading order."""
    allowed = source_dates(source_text)
    return [m.group(0).strip() for m in DATE.finditer(body) if (int(m.group(2)), int(m.group(3))) not in allowed]


def scrub_dates(body, source_text):
    """Drop unsupported dates that sit where dropping them leaves a grammatical sentence; return (body, dropped).

    Dropping loses information but never states a wrong date. A date the pattern cannot drop safely is left in
    place for the caller to report.
    """
    allowed, dropped = source_dates(source_text), []

    def drop(match):
        if (int(match.group(1)), int(match.group(2))) in allowed:
            return match.group(0)
        dropped.append(match.group(0).strip())
        return ''
    cleaned = DROPPABLE.sub(drop, body)
    return (re.sub(r'[ \t]{2,}', ' ', cleaned).strip() if dropped else body), dropped


def describe_dates(source_text):
    """The supported dates as text for a prompt: "11월 27일, 11월 28일" or "없음"."""
    return ', '.join(f'{m}월 {d}일' for m, d in sorted(source_dates(source_text))) or '없음'


def validate_claims(body, source_text):
    """Cheap source checks; never silently correct a date or waive review."""
    if blocked(body) or any(term in body for term in HARMFUL):
        raise RuntimeError('Blocked or harmful wording in narration')
    for claim in ('최초', '유일'):
        if claim in body and claim not in source_text:
            raise RuntimeError(f'Unsupported superlative: {claim}')
    if re.search(r'\d+(?:현대|현재|오늘|이번)', body):
        raise RuntimeError('Malformed numeric fragment in narration')
    if re.search(r'(?<!\d)20\d{3,}\s*년', body):
        raise RuntimeError('Malformed year in narration')              # 2026-12-02 draft hook: "2022026년"
    allowed = set(re.findall(r'(?<!\d)(20\d{2})(?!\d)', source_text)) | {str(now().year)}
    for year in re.findall(r'(?<!\d)(20\d{2})\s*년', body):
        if year not in allowed:
            raise RuntimeError(f'Unsupported year: {year}')


def validate(script, stories, relaxed=False):
    if blocked(script):
        raise RuntimeError('Blocked topic in script')
    if any(term in script for term in HARMFUL):
        raise RuntimeError('Harmful wording in script')
    headings = re.findall(r'^## .*\| (.+)$', script, re.M)
    if headings != ['훅','맥락','핵심 1','핵심 2','핵심 3','시사점','요약 + 예고']:
        raise RuntimeError('Invalid section order')
    if script.count('[SHORTS_HOOK]') != 3:
        raise RuntimeError('Missing extraction hooks')
    for story in stories:
        if story['sources'][0]['url'] not in script:
            raise RuntimeError('Missing source disclosure')
    body = re.sub(r'^##.*$|^\[화면 출처.*$', '', script, flags=re.M).replace('[SHORTS_HOOK]', '')
    words = len(body.split())
    low, high = (380, 620) if relaxed else (460, 560)       # a last-chance script may have lost sentences to the reviewer
    if not low <= words <= high:
        raise RuntimeError(f'Script has {words} words, needs {low}–{high} for natural 5-minute narration')
    source_text = ' '.join(s['body'] for story in stories for s in story['sources']) + now().strftime('%Y년 %m월 %d일')
    validate_claims(body, source_text)
    today = now()
    if not re.search(fr'{today.year}년\s*0?{today.month}월\s*0?{today.day}일', body):
        raise RuntimeError('Missing explicit briefing date')
    return words
