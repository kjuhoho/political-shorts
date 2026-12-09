"""2026-12-10: longform titles are varied and written to be noticed, but only from what the article says."""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from .daily import choose_title, write_titles
from .test_editorial import passing
from .title_ideas import (GUIDE, TITLE_PATTERNS, preferred_pattern, recent_titles, title_problems, title_request,
                          too_alike, vet_titles)

SOURCE = ('국세청은 법인 명의 고가주택 2,639채를 전수 조사한 결과 1,097채가 사적으로 쓰였다고 밝혔다. '
          '총리는 이를 “명백한 반칙”이라며 편법을 차단하겠다고 말했다. 국회는 10일 표결을 한다.')
HEADLINES = ['법인 명의 고가주택 사적 이용 적발', '조희대 탄핵소추안 본회의 보고', '한준호 청문회']
GOOD = '법인 주택 1,097채 사적 이용, 국세청이 밝힌 결과'


def problems(title, recent=()):
    return title_problems(title, SOURCE, HEADLINES, list(recent))


class VettingACandidate(unittest.TestCase):
    def test_a_title_made_of_source_facts_passes(self):
        for title in (GOOD, '총리 “명백한 반칙”, 법인 주택 어떻게 막나', '법인 주택 전수조사, 사적 이용은 왜 이렇게 많았을까?'):
            self.assertEqual(problems(title), [], title)

    def test_length_is_16_to_48_characters(self):
        self.assertTrue(problems('법인 주택 사적 이용?'))                       # 12 characters
        self.assertTrue(problems('법인 주택 사적 이용 ' + '가' * 40))
        self.assertEqual(problems('법인 주택 1,097채가 사적으로 쓰였다는 뜻은?'), [])

    def test_sensational_words_and_the_old_fixed_tag_are_refused(self):
        self.assertIn('자극적 표현', problems('충격 법인 주택 1,097채 사적 이용 실태'))
        for title in ('[5분 브리핑] 법인 주택 1,097채 사적 이용', '오늘 정치 5분 정리: 법인 주택 1,097채 사적 이용',
                      '법인 주택 1,097채 사적 이용 #정치'):
            self.assertIn('고정 꼬리표·해시태그', problems(title), title)

    def test_a_number_must_come_from_the_article(self):
        self.assertTrue([p for p in problems('법인 주택 3,000채 사적 이용, 국세청 결과') if '숫자' in p])
        self.assertEqual(problems('법인 주택 1,097채 사적 이용, 국세청 결과'), [])        # comma or not, it is in the source
        self.assertEqual(problems('법인 주택 1097채 사적 이용, 국세청 결과'), [])
        self.assertEqual(problems('법인 주택 사적 이용 세 가지 쟁점, 5분 만에'), [])      # the video's own shape is not a claim
        self.assertEqual(problems('법인 주택 사적 이용 3가지 쟁점 정리'), [])

    def test_a_quotation_must_be_in_the_article(self):
        self.assertEqual(problems('총리 “명백한 반칙” 법인 주택 사적 이용'), [])
        self.assertTrue([p for p in problems('총리 “역대급 위법” 법인 주택 사적 이용') if '인용' in p])
        self.assertTrue([p for p in problems("총리 '엄벌 예고' 법인 주택 사적 이용") if '인용' in p])

    def test_the_title_must_name_the_issue(self):
        self.assertIn('핵심 이슈의 이름이 제목에 없음', problems('오늘 꼭 알아야 할 정치 소식 모음 정리해 드립니다'))

    def test_the_issue_may_be_named_by_the_stem_of_a_long_headline_word(self):
        # the headline says 탄핵소추안; a title that says 탄핵소추 names the same issue
        headlines = ['조희대 탄핵소추안 본회의 보고']
        self.assertEqual(title_problems('탄핵소추 표결을 앞둔 국회, 쟁점은 무엇일까', SOURCE, headlines, []), [])
        self.assertIn('핵심 이슈의 이름이 제목에 없음',
                      title_problems('이번 주 국회 일정과 표결 쟁점을 정리했습니다', SOURCE, headlines, []))

    def test_a_title_close_to_a_recent_one_is_refused(self):
        recent = ['법인 주택 사적 이용, 국세청 전수조사 결과는?']
        self.assertIn('최근 제목과 비슷함', problems('법인 주택 사적 이용, 총리 “명백한 반칙”', recent))    # same opening
        self.assertIn('최근 제목과 비슷함', problems('국세청 전수조사 결과 법인 주택 사적 이용은?', recent))   # same words, new order
        self.assertEqual(problems('총리 “명백한 반칙”, 법인 주택은 어떻게 막나', recent), [])
        # about half the word pairs shared: related, but a different headline; only a near copy is refused
        self.assertEqual(problems('국세청 전수조사 발표, 총리 “명백한 반칙”이라는 법인 주택 문제', recent), [])
        self.assertTrue(too_alike('가나다라마 바사', '가나다라마 아자'))
        self.assertFalse(too_alike('서로 전혀 다른 제목입니다', '완전히 별개의 문장 구성'))


class RankingWhatThePassingOnesLookLike(unittest.TestCase):
    def answer(self, *pairs):
        return {'titles': [{'pattern': pattern, 'title': title} for pattern, title in pairs]}

    def test_the_frame_of_the_day_comes_first_then_the_models_own_order(self):
        answer = self.answer(('질문형', '법인 주택 사적 이용, 왜 이렇게 많았을까?'), ('핵심 사실형', GOOD),
                             ('대비형', '법인 주택, 국세청은 “명백한 반칙”이라 했지만 쟁점은?'))
        for preferred, first in (('핵심 사실형', GOOD), ('질문형', '법인 주택 사적 이용, 왜 이렇게 많았을까?')):
            self.assertEqual(vet_titles(answer, SOURCE, HEADLINES, [], preferred)['accepted'][0], first)
        self.assertEqual(vet_titles(answer, SOURCE, HEADLINES, [], '다음 일정형')['accepted'][0],
                         '법인 주택 사적 이용, 왜 이렇게 많았을까?')

    def test_refused_candidates_are_listed_with_their_reasons(self):
        answer = self.answer(('핵심 사실형', GOOD), ('질문형', '충격 법인 주택 1,097채 사적 이용 실태'), ('발언형', '짧다'))
        result = vet_titles(answer, SOURCE, HEADLINES, [], '핵심 사실형')
        self.assertEqual(result['accepted'], [GOOD])
        self.assertEqual([r['title'] for r in result['rejected']], ['충격 법인 주택 1,097채 사적 이용 실태', '짧다'])
        self.assertTrue(all(r['problems'] for r in result['rejected']))

    def test_bad_answers_give_nothing_instead_of_an_error(self):
        for answer in ({}, {'titles': 'x'}, {'titles': [None, 3, {}, {'title': ''}]}, None, []):
            self.assertEqual(vet_titles(answer, SOURCE, HEADLINES, [], '질문형'), dict(accepted=[], rejected=[]))

    def test_a_multi_line_title_is_refused_not_flattened(self):
        result = vet_titles({'titles': [{'title': GOOD + '\n이 제목은 국세청 조사를 다룹니다.'}]}, SOURCE, HEADLINES, [], '질문형')
        self.assertEqual(result['accepted'], [])
        self.assertEqual(result['rejected'][0]['problems'], ['여러 줄 제목'])

    def test_markdown_and_stray_brackets_are_cleaned_and_duplicates_dropped(self):
        answer = self.answer(('핵심 사실형', '**' + GOOD + '**'), ('질문형', GOOD), ('대비형', GOOD + ']'))
        self.assertEqual(vet_titles(answer, SOURCE, HEADLINES, [], '핵심 사실형')['accepted'], [GOOD])


class TheFrameMovesEveryDay(unittest.TestCase):
    def test_five_days_use_five_different_frames_and_then_repeat(self):
        start = date(2026, 12, 10)
        frames = [preferred_pattern(start + timedelta(days=n)) for n in range(10)]
        self.assertEqual(set(frames[:5]), set(TITLE_PATTERNS))
        self.assertEqual(frames[:5], frames[5:])
        self.assertNotEqual(frames[0], frames[1])

    def test_every_frame_has_a_guide_line_in_the_request(self):
        self.assertEqual(set(GUIDE), set(TITLE_PATTERNS))
        text = title_request(HEADLINES, SOURCE, '대비형', ['어제 제목입니다'], '2026년 12월 10일')
        for name in TITLE_PATTERNS:
            self.assertIn(name + ':', text)
        for needle in ('어제 제목입니다', HEADLINES[0], '오늘 가장 먼저 고려할 틀: 대비형', "'5분 브리핑' 같은 고정 꼬리표", SOURCE):
            self.assertIn(needle, text)


class RecentTitles(unittest.TestCase):
    def test_titles_come_back_newest_first_from_receipts_that_recorded_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name, body in (('longform-2026-12-02.json', {'status': 'uploaded'}),                  # an old receipt: no title
                               ('longform-2026-12-09.json', {'title': '어제 제목'}),
                               ('longform-2026-12-10.json', {'title': '오늘 제목'}),
                               ('content-abc.json', {'title': '내용 영수증'}),
                               ('longform-2026-12-11.json', 'not json')):
                (folder / name).write_text(body if isinstance(body, str) else json.dumps(body, ensure_ascii=False), encoding='utf-8')
            self.assertEqual(recent_titles(folder), ['오늘 제목', '어제 제목'])
            self.assertEqual(recent_titles(folder, limit=1), ['오늘 제목'])
        self.assertEqual(recent_titles(Path(tmp) / 'missing'), [])


def fake_stories():
    return [dict(headline=h, sources=[dict(name='출처', url=f'https://e.org/{n}', published='2026-12-10', title=h, body=SOURCE)])
            for n, h in enumerate(HEADLINES)]


class WritingTitles(unittest.TestCase):
    def run_write(self, answer=None, error=None):
        writer = Mock()
        if error:
            writer.json.side_effect = error
        else:
            writer.json.return_value = answer
        with patch('longform_system.daily.evidence', return_value=SOURCE), \
                patch('longform_system.daily.recent_titles', return_value=['어제 제목']) as recent:
            result = write_titles(writer, fake_stories(), date(2026, 12, 10))
        return result, writer, recent

    def test_the_request_carries_the_frame_of_the_day_the_recent_titles_and_the_headlines(self):
        result, writer, _ = self.run_write({'titles': [{'pattern': '핵심 사실형', 'title': GOOD}]})
        prompt = writer.json.call_args.args[0]
        self.assertIn(f'오늘 가장 먼저 고려할 틀: {preferred_pattern(date(2026, 12, 10))}', prompt)
        self.assertIn('어제 제목', prompt)
        self.assertIn('2026년 12월 10일', prompt)
        self.assertIn('1. ' + HEADLINES[0], prompt)
        self.assertEqual(result['accepted'], [GOOD])
        self.assertEqual(result['pattern'], preferred_pattern(date(2026, 12, 10)))

    def test_a_model_that_cannot_answer_gives_no_candidates_instead_of_failing_the_day(self):
        for error in (RuntimeError('Longform API budget exhausted; no paid fallback'), ValueError('not json')):
            result, _, _ = self.run_write(error=error)
            self.assertEqual(result['accepted'], [])
            self.assertTrue(result['error'])


class ChoosingTheTitle(unittest.TestCase):
    PLAIN = '법인 명의 고가주택 사적 이용 적발 | 오늘 정치 5분 브리핑'

    def choose(self, ideas, reviews, relaxed=False):
        """reviews: one entry per title review in order: a report or an exception."""
        calls = []

        def fake_review(writer, text, sources, kind='script', source_bundle=None):
            calls.append(text)
            outcome = reviews[len(calls) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.evidence', return_value=SOURCE), \
                patch('longform_system.daily.write_titles', return_value=ideas), \
                patch('longform_system.daily.review', side_effect=fake_review):
            chosen = choose_title(Mock(), fake_stories(), self.PLAIN, Path(tmp), relaxed)
            saved = json.loads((Path(tmp) / 'title-candidates.json').read_text(encoding='utf-8'))
        return chosen, calls, saved

    def ideas(self, *titles):
        return dict(accepted=list(titles), rejected=[], pattern='질문형')

    def test_the_first_creative_title_that_passes_the_review_is_used(self):
        (title, report), calls, saved = self.choose(self.ideas('제목 가', '제목 나'), [passing()])
        self.assertEqual((title, calls), ('제목 가', ['제목 가']))
        self.assertEqual(saved['tried'][0]['accepted'], True)
        self.assertEqual(saved['plain'], self.PLAIN)

    def test_a_rejected_title_gives_way_to_the_next_one_and_at_most_two_are_reviewed(self):
        failing = dict(passing(), facts_ok=False, score=60)
        (title, _), calls, saved = self.choose(self.ideas('제목 가', '제목 나', '제목 다'), [failing, passing()])
        self.assertEqual((title, calls), ('제목 나', ['제목 가', '제목 나']))
        self.assertEqual([t['accepted'] for t in saved['tried']], [False, True])
        (title, _), calls, _ = self.choose(self.ideas('제목 가', '제목 나', '제목 다'), [failing, failing, passing()])
        self.assertEqual((title, calls), (self.PLAIN, ['제목 가', '제목 나', self.PLAIN]))      # then the plain title is reviewed

    def test_no_creative_title_means_the_plain_title(self):
        (title, _), calls, _ = self.choose(self.ideas(), [passing()])
        self.assertEqual((title, calls), (self.PLAIN, [self.PLAIN]))

    def test_a_review_that_cannot_run_stops_the_creative_search_and_falls_back(self):
        (title, _), calls, saved = self.choose(self.ideas('제목 가', '제목 나'), [RuntimeError('Longform API budget exhausted'), passing()])
        self.assertEqual((title, calls), (self.PLAIN, ['제목 가', self.PLAIN]))
        self.assertIn('budget', saved['tried'][0]['error'])

    def test_a_normal_attempt_never_uses_a_title_that_could_not_be_reviewed(self):
        with self.assertRaisesRegex(RuntimeError, 'budget exhausted'):                             # the real cause, not a generic one
            self.choose(self.ideas(), [RuntimeError('Longform API budget exhausted')])
        with self.assertRaisesRegex(RuntimeError, 'Title failed review'):
            self.choose(self.ideas(), [dict(passing(), safety_ok=False)])                          # a rejected plain title

    def test_a_last_chance_attempt_uses_the_plain_title_when_no_review_can_run(self):
        (title, report), _, _ = self.choose(self.ideas(), [RuntimeError('Longform API budget exhausted')], relaxed=True)
        self.assertEqual(title, self.PLAIN)
        self.assertTrue(report['safety_ok'] and report['unreviewed'])

    def test_a_last_chance_attempt_accepts_a_creative_title_with_a_low_score_when_it_is_safe(self):
        low = dict(passing(), score=70, balance_ok=False)
        (title, _), _, _ = self.choose(self.ideas('제목 가'), [low], relaxed=True)
        self.assertEqual(title, '제목 가')
        with self.assertRaises(RuntimeError):                                                      # unsafe is never used
            self.choose(self.ideas(), [dict(low, safety_ok=False)], relaxed=True)


if __name__ == '__main__':
    unittest.main()
