"""Explanation-first editorial contract, within existing generation/review calls."""
import re
VERSION = 3
GENERATION_ORDER = (2,3,4,0,1,5,6)

COMMON = '''편집 원칙: 발표문 낭독이 아니라 시청자 질문에 답하는 설명 영상이다.
새로 이해할 차이·조건·작동 원리 하나를 남겨라. '중요합니다/주목됩니다/파장이 큽니다'
만으로 중요성을 대신하지 마라. 관료적 표현은 즉시 쉬운 말로 풀고 한 문장에 한 생각만 담아라.
근거에 있는 구체적 사례·전후 차이·절차 중 하나로 설명하되 없는 예시/인과/생활 영향은 만들지 마라.
질문을 던지면 같은 이슈 안에서 답하라. 결론을 숨겨 끝까지 보라고 하거나 공포·진영 갈등으로 유인하지 마라.
관계없는 세 이슈를 같은 원인으로 묶지 마라. 같은 발표를 세 번 요약하지 마라.
원문이 '전날'·'어제'로 밝힌 일은 그 표현대로 쓰고, 보도일이나 브리핑 날짜를 사건이 일어난 날로 쓰지 마라.
2026-12-03~08 여섯 날의 실패는 거의 모두 원문에 없는 문장 때문이었다. 이유·효과·의도·전망·평가는 원문이 누군가의 말로
밝힌 경우에만 그 사람의 말로 귀속해 쓴다. '~할 수 있습니다', '~로 이어질 것입니다', '압력으로 작용했습니다' 같은 해석을
보태지 마라. 원문에 없는 '입장을 내놓지 않았다/언급이 없었다'는 서술도 만들지 마라(확보한 자료에서 확인하지 못했다고 쓴다).
'함께/동시에/별도로', '각각/모두'는 원문이 쓴 그대로만 쓴다. 내일 할 확인 예고는 요약 구간에서만 말한다.'''


VIEWPOINT_COMMON = COMMON + '''
이 영상은 같은 사건을 진보 성향·보수 성향으로 분류되는 매체가 어떻게 다르게 다뤘는지 나란히 보여 주는 영상이다.
판단은 시청자의 몫이다. 어느 쪽이 맞다고 결론짓지 말고 두 쪽에 같은 분량과 같은 어조를 줘라.
각 시각은 자료에 나오는 매체 이름이나 정당·인물의 말로 귀속한다('한겨레는 ~라고 보도했습니다',
'조선일보는 ~라고 전했습니다'). '진보는 ~라고 생각한다', '보수는 ~를 원한다'처럼 한 진영 전체의 생각으로 일반화하지 마라.
자료에 없는 주장을 어느 쪽에도 만들어 붙이지 말고, 한쪽 보도에 없는 쟁점을 그쪽이 외면했다고 단정하지 마라.
매체 이름 앞의 '진보 성향', '보수 성향'은 채널이 붙인 대략적인 분류임을 처음 한 번만 밝히고 평가 어휘는 쓰지 마라.'''


def viewpoint_direction(index):
    if index == 2:
        return VIEWPOINT_COMMON+'''\n이 구간은 '확인된 사실'이다. 통신·방송 보도에서 확인되는 사실만 쓴다. 진영별 해석은 다음 두 구간의 몫이니 넣지 마라.
이슈 구성: ①첫 문장은 '무슨 일이 있었을까요?'처럼 사건을 묻는 물음 ②누가 무엇을 했는지, 절차·일정·수치(근거 있는 것만)
③어디가 쟁점인지('쟁점은 ~입니다') ④'정리하면 ~입니다'로 확인된 사실만 답하는 마지막 문장.
아직 확인되지 않은 점이 있으면 한 문장으로 밝혀라.'''
    if index in (3, 4):
        who = '진보 성향' if index == 3 else '보수 성향'
        return VIEWPOINT_COMMON+f'''\n이 구간은 {who}으로 분류되는 매체의 보도와 논조만 설명한다. 반대쪽 시각은 다음·이전 구간의 몫이니 이 구간에서 반박하거나 끌어오지 마라.
이슈 구성: ①첫 문장은 '{who}으로 분류되는 매체는 이 사안을 어떻게 다뤘을까요?'처럼 물음 ②자료의 매체 이름을 밝히고
무엇을 사실로 강조했고 누구의 말을 인용했는지 ③'차이는', '강조점은'처럼 같은 사실을 놓고 이 매체들이 무엇에 무게를 뒀는지
자료의 문장으로 설명(자료에 없으면 짐작하지 마라) ④'정리하면 이 매체들은 ~을 쟁점으로 다뤘습니다'로 마무리(옳고 그름 평가 금지).
이슈 안에서 '내일은 ~확인하겠습니다' 같은 예고를 하지 마라.'''
    if index == 0:
        return VIEWPOINT_COMMON+'''\n같은 사건을 진보 성향 매체와 보수 성향 매체가 어떻게 다르게 다뤘는지 묻는 물음 한 문장으로 시작한다. 사건 이름을 넣어라.
날짜는 사건일이 아니라 브리핑 기준일로, 물음 뒤 문장에 '2026년 12월 01일 브리핑입니다'처럼 넣는다.
'가장 큰 파장' 같은 빈 과장 금지. 어느 쪽이 맞는지 이 영상이 정해 주는 것이 아니라 두 보도를 나란히 보여 주는 영상임을 알려라.'''
    if index == 1:
        return VIEWPOINT_COMMON+'\n훅을 반복하지 말고, 두 시각을 이해하는 데 필요한 사건의 배경과 용어를 먼저 풀어라. 한쪽의 해석을 배경으로 쓰지 마라.'
    if index == 5:
        return VIEWPOINT_COMMON+('\n앞 구간에서 설명한 확인된 사실, 진보 성향 매체의 보도, 보수 성향 매체의 보도를 되풀이하지 말고, 두 보도가 갈리는 지점과 겹치는 지점을 설명하라.'
                                 '\n같은 사실을 놓고 각각 무엇에 무게를 뒀는지, 어느 사실은 양쪽 보도에 모두 있는지를 앞 구간 내용으로만 비교한다.'
                                 '\n시청자가 직접 확인할 수 있는 근거(공식 발표, 설명란의 원문 링크)를 알려라. 어느 쪽이 옳다고 결론짓거나 전망을 단정하지 마라.')
    return VIEWPOINT_COMMON+'''\n기사 제목 세 줄이 아니라 확인된 사실, 진보 성향 매체의 시각, 보수 성향 매체의 시각을 하나씩 요약하고 어디서 갈렸는지 한 문장으로 답하라.
예고는 자료로 확인되는 구체적 후속 확인 항목을 말하라. 일정이 없으면 내일 결과가 나온다고 약속하지 마라.'''


def direction(index, mode='brief'):
    if mode == 'viewpoints':
        return viewpoint_direction(index)
    if 2 <= index <= 4:
        return COMMON+'''\n이슈 구성(문장 단위로 지켜라): ①첫 문장은 시청자가 궁금해할 물음('~일까요?')이거나
'겉으로는 A지만 실제로는 B'처럼 원문에서 확인되는 차이를 보이는 문장 ②확인된 변화(근거 있는 사실)
③원문이 밝힌 이유·조건·절차·배경, 또는 확인된 두 사실(전후·양측 주장)이 어떻게 다른지를 '이유는', '차이는',
'조건은' 같은 말로 푼 문장. 원문이 이유를 밝히지 않았으면 이유를 짐작해 쓰지 말고 확인된 차이를 풀어라
④'정리하면 ~입니다'처럼 첫 물음에 ②·③의 확인된 사실만으로 답하는 마지막 문장(전망·영향 단정 금지).
첫 문장은 발표 기관 소개보다 핵심 물음/차이를 담되 따로 추출해도 이해되어야 한다.
아직 모르는 점이 있으면 ③과 ④ 사이에 한 문장으로 밝혀라. 추상적인 의미 부여로 끝내지 마라.
이슈 안에서 '내일은 ~확인하겠습니다' 같은 예고를 하지 마라.'''
    if index == 0:
        return COMMON+'''\n이미 작성된 핵심 이슈가 답할 수 있는 구체적인 물음 한 문장('~일까요?', '~는 무엇이 다를까요?')으로 시작한다.
사실을 나열하는 문장으로 시작하지 마라. 이 물음은 요약에서 답한다.
날짜는 사건일이 아니라 브리핑 기준일로, 물음 뒤 문장에 '2026년 12월 01일 브리핑입니다'처럼 넣는다.
'가장 큰 파장' 같은 빈 과장 금지.
세 기사의 제목을 읽는 대신 이번 영상에서 무엇을 구별할 수 있는지 알려라.'''
    if index == 1:
        return COMMON+'\n훅을 반복하지 말고 핵심 설명에 필요한 배경/용어를 먼저 풀어라.'
    if index == 5:
        return COMMON+('\n이미 설명한 사건을 반복하지 말고, 원문이 아직 정해지지 않았다고 밝힌 절차·일정·쟁점만 설명하라.'
                      '\n원문에 그런 내용이 없으면 이번 자료에서는 확인하지 못했다고 쓰고, 의미·효과·의도를 짐작해 보태지 마라.'
                      '\n한 이슈의 사실을 다른 이슈와 섞지 마라(사람·시간·장소·행동을 바꾸지 마라).')
    return COMMON+'''\n기사 제목 세 줄이 아니라 각 질문의 답을 하나씩 요약하라.
예고는 자료로 확인되는 구체적 후속 확인 항목을 말하라. 일정이 없으면 내일 결과가 나온다고 약속하지 마라.'''


def review_contract(kind):
    scope = ('도입의 질문과 요약의 답이 대응하는지, 맥락은 용어/배경을 풀고 시사점은 판단 조건을 주는지'
             if kind == 'framing' else '이슈 안에서 물음/차이를 제시하고 원리·조건·비교를 설명해 답하는지')
    return f"""\n설명력 검수 v{VERSION}: {scope} 평가한다.
표면적인 물음표, '쉽게 말하면', '중요합니다'만 있으면 통과시키지 마라.
대본(검수 대상)은 문장마다 [S번호]가 붙어 있다. 물음·설명·답은 원문(검증 자료)이 아니라 이 대본에서 고르고,
문장 번호(정수)로만 답하라. 원문에 물음이 없어도 대본에 있으면 된다. 해당하는 문장이 없으면 0.
추가 JSON editorial: {{"question_sentence":시청자 물음 또는 겉보기와 실제의 차이를 제시한 대본 문장 번호,
"explanation_sentence":원리·조건·이유를 푼 대본 문장 번호,
"payoff_sentence":물음에 답하거나 새로 이해할 점을 말한 대본 문장 번호,
"source_quote":"설명을 뒷받침하는 원문 구절을 그대로 복사. 확실하지 않으면 빈 문자열",
"question_answered":true,"adds_understanding":true,"non_repetitive":true,
"reason":"구체적 판단 이유"}}.
물음 문장은 의문문이 아니어도 '겉으로는 A지만 실제로는 B'처럼 궁금증을 만드는 차이면 인정한다.
세 번호는 서로 다른 문장을 고른다. 정말 없는 요소만 0으로 하고 해당 판단을 false로 한다.
설명 부족을 사실 오류 findings에 억지로 넣지 마라. 원문에 없는 설명/비유를 만들라고 권하지 마라."""


LABEL = re.compile(r'\[[^\]\n]+\]')            # a section label line such as [훅] is not a sentence
MARK = re.compile(r'\[S\d+\]\s*')


def sentences(text):
    """The script's sentences in reading order. Reviewer and audit both number them with this one function."""
    found = []
    for line in str(text).splitlines():
        line = line.strip()
        if line and not LABEL.fullmatch(line):
            found.extend(part.strip() for part in re.split(r'(?<=[.!?])\s+', line) if part.strip())
    return found


def labeled(text):
    """The text as the reviewer reads it: every sentence prefixed [S1], [S2], ... Section labels stay as they are."""
    out, number = [], 0
    for line in str(text).splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if LABEL.fullmatch(stripped):
            out.append(stripped)
            continue
        parts = []
        for part in re.split(r'(?<=[.!?])\s+', stripped):
            if part.strip():
                number += 1
                parts.append(f'[S{number}] {part.strip()}')
        out.append(' '.join(parts))
    return '\n'.join(out)


def asking(text):
    """Numbers of the sentences that end with a question mark: a hint for the reviewer, never a verdict.

    2026-12-01 (run 46568527741): the reviewer answered question_sentence 0 for an issue whose first sentence was
    "...합의가 안 된 이유가 뭘까요?", then the retry did the same; each miss costs a repair and a re-review.
    """
    return [n for n, sentence in enumerate(sentences(text), 1) if sentence.rstrip('"\'”’» ').endswith('?')]


def unlabeled(quote):
    return MARK.sub('', quote) if isinstance(quote, str) else quote


def _grams(value, size=3):
    value = re.sub(r'\s+', '', value)
    return {value[i:i + size] for i in range(len(value) - size + 1)}


MIN_SUPPORT = 0.08       # share of a script sentence's 3-grams that one source sentence must share (real scripts: median 0.15)


def best_support(claims, sources):
    """The source sentence that shares the most wording with the script sentences that carry the explanation.

    Used when the reviewer's own source_quote is missing or not literal. A paraphrase of real source text always
    shares some wording with it; an explanation made up from nothing does not, and then the answer is ''.
    """
    candidates = [part.strip() for line in str(sources).splitlines()
                  for part in re.split(r'(?<=[.!?])\s+', line) if len(part.strip()) >= 8]
    best, found = MIN_SUPPORT, ''
    for claim in claims:
        grams = _grams(claim)
        for candidate in candidates:
            share = len(grams & _grams(candidate)) / len(grams) if grams else 0
            if share >= best:
                best, found = share, candidate
    return found[:200]


def audit(report,text,sources):
    """Validate evidence fields; absence of learning value is a real hold, not a parser failure.

    The reviewer names the script sentences (by number) that carry the question, the explanation and the answer;
    asking it to copy them out as exact quotes failed more often than the scripts did (2026-11-28..12-01: empty
    quotes, or quotes taken from the article). Older reports with *_quote fields are still accepted.
    """
    item = report.get('editorial')
    if not isinstance(item,dict):
        return ['editorial 객체가 없습니다.']
    errors=[]
    norm=lambda s:' '.join(s.split())
    for field in ('question_answered','adds_understanding','non_repetitive'):
        if type(item.get(field)) is not bool:
            errors.append('editorial.'+field+' 불리언이 없습니다.')
    if any(key in item for key in ('question_sentence','explanation_sentence','payoff_sentence')):
        lines=sentences(text)
        for field in ('question','explanation','payoff'):
            number=item.get(field+'_sentence')
            if type(number) is not int or not 0<=number<=len(lines):
                errors.append(f'editorial.{field}_sentence는 대본 문장 번호(0~{len(lines)})여야 합니다.')
            else:
                item[field+'_quote']=lines[number-1] if number else ''
        quote=item.get('source_quote')
        if not (isinstance(quote,str) and len(quote.strip())>=4 and norm(quote) in norm(sources)):
            # The explanation must still rest on the article: look for the article sentence it paraphrases.
            claims=[item.get('explanation_quote'),item.get('payoff_quote')]
            item['source_quote']=best_support([c for c in claims if c],sources)
            item['source_quote_found_by_audit']=bool(item['source_quote'])
    else:
        for field in ('question_quote','explanation_quote','payoff_quote','source_quote'):
            value=item.get(field)
            original=sources if field=='source_quote' else text
            if not isinstance(value,str) or (value and (len(value.strip())<4 or norm(value) not in norm(original))):
                errors.append('editorial.'+field+'는 정확한 연속 인용이어야 합니다.')
    if not isinstance(item.get('reason'),str) or not item['reason'].strip():
        errors.append('editorial.reason이 없습니다.')
    if not errors:
        report['editorial_ok'] = (all(item[k] for k in ('question_answered','adds_understanding','non_repetitive'))
                                 and all(item[k].strip() for k in ('question_quote','explanation_quote','payoff_quote','source_quote'))
                                 and item['explanation_quote'] != item['question_quote'])
    return errors
