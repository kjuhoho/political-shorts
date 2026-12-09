import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from longform_system.guards import (accepted, grounded, ground_quote, review, publication_reviews_ok, grounding_errors, RUBRIC,
                                    source_dates, unsupported_dates, scrub_dates, describe_dates)
from longform_system.ledger import Ledger
from longform_system.renderer import clean_script
from longform_system.research import blocked

# 2026-11-21 (run 44919004464): the reviewer found a REAL date error but "completed" its source quote with a date
# prefix that is not in the article, so the finding was thrown out as ungrounded and the day failed.
SOURCE = ('(서울=연합뉴스) 김정진 기자 = 국회 예산결산특별위원회 예산안조정소위는 21일 내년도 지역사랑상품권 예산을 '
          '놓고 공방을 벌인 끝에 심사를 일단 보류키로 했다. 더불어민주당은 정부 원안 유지 필요성을 강조했다.')
SCRIPT = '2026년 11월 22일, 국회 예산소위가 내년도 지역사랑상품권 예산을 심사 보류한 뒤 양당이 격돌했습니다.'
PADDED = ('2026년 11월 21일, 국회 예산결산특별위원회 예산안조정소위는 21일 내년도 지역사랑상품권 예산을 '
          '놓고 공방을 벌인 끝에 심사를 일단 보류키로 했다.')


def failing_review(source_quote):
    return dict(score=78, facts_ok=True, dates_ok=False, balance_ok=True, safety_ok=True,
                issues=['사건일 불일치'], findings=[dict(
                    script_quote='2026년 11월 22일, 국회 예산소위가 내년도 지역사랑상품권 예산을 심사 보류한 뒤',
                    source_quote=source_quote, reason='대본은 22일, 원문은 21일')])


class QuoteGrounding(unittest.TestCase):
    def test_real_finding_survives_a_quote_padded_with_words_not_in_the_source(self):
        report = failing_review(PADDED)
        writer = Mock()
        writer.json.return_value = dict(report, editorial=dict(
            question_quote='', explanation_quote='', payoff_quote='', source_quote='',
            question_answered=False, adds_understanding=False, non_repetitive=True, reason='x'))
        result = review(writer, SCRIPT, SOURCE)                    # used to raise "did not ground its findings"
        self.assertEqual(writer.json.call_count, 1)
        quote = result['findings'][0]['source_quote']
        self.assertIn(quote, SOURCE)                               # now literal, so the repair step gets real evidence
        self.assertNotIn('2026년 11월 21일,', quote)
        self.assertEqual(result['quotes_trimmed'], ['findings[0].source_quote'])
        self.assertFalse(accepted(result))                         # the date error itself still blocks the script

    def test_exact_quotes_are_returned_unchanged(self):
        exact = '국회 예산결산특별위원회 예산안조정소위는 21일 내년도'
        self.assertEqual(ground_quote(exact, SOURCE), exact)

    def test_invented_or_short_quotes_are_still_rejected(self):
        self.assertIsNone(ground_quote('원문 어디에도 없는 문장입니다. 전혀 다른 내용입니다.', SOURCE))
        self.assertIsNone(ground_quote('예산을 놓고', 'x ' + SOURCE[:5]))                  # under 4 usable characters of proof
        # only a 22-character stretch is real, inside a 120-character claim: below the 50% share
        claim = '국회 예산결산특별위원회 예산안조정소위는 21일 ' + '전혀 다른 내용을 길게 덧붙여 만든 문장입니다. ' * 5
        self.assertIsNone(ground_quote(claim, SOURCE))
        # a real stretch under 20 characters is not enough
        self.assertIsNone(ground_quote('내년도 지역사랑상품권 예산 그리고 없는 말', SOURCE))

    def test_an_ungrounded_review_still_fails_after_two_attempts(self):
        writer = Mock()
        writer.json.return_value = failing_review('원문에 전혀 없는 인용문입니다. 지어낸 문장입니다.')
        with self.assertRaises(RuntimeError):
            review(writer, SCRIPT, SOURCE)
        self.assertEqual(writer.json.call_count, 2)


ARTICLE = ('출처 연합 | 국내 보도 | 발행 2026-11-27T19:13:08+09:00 | https://example.org/1\n제목\n'
           '윤리심판원은 27일 중징계를 의결했다. 재심은 60일 이내에 신청해야 한다.')


class BriefingDateIsNotAnEventDate(unittest.TestCase):
    """2026-11-28..12-01: every 핵심 section opened with the briefing date, a day after the events it described."""

    def test_a_bare_day_belongs_to_the_month_of_the_article(self):
        self.assertEqual(source_dates(ARTICLE), {(11, 27)})              # "60일" is a duration, not a day
        self.assertEqual(source_dates('발행 2026-12-01T00:00:09+09:00\n회의는 30일 열렸다.'), {(11, 30)})
        self.assertEqual(source_dates('발행 2026-11-27T10:00:00+09:00\n12월 3일에 열린다.'), {(12, 3)})

    def test_the_publication_day_counts_only_when_the_article_names_no_day(self):
        self.assertEqual(source_dates('발행 2026-11-27T19:13:08+09:00\n김 대표는 이날 말했다.'), {(11, 27)})
        self.assertEqual(source_dates('발행 2026-11-27T19:13:08+09:00\n김 대표는 이날 말했다. 3일 뒤 총회가 열린다.'), {(11, 3)})
        self.assertEqual(source_dates('발행 2026-11-27T19:13:08+09:00\n김 대표가 말했다.'), set())
        # an article that dates its event does not also stand for its publication day
        self.assertEqual(source_dates('발행 2026-11-27T19:13:08+09:00\n11월 20일 이날 말했다.'), {(11, 20)})

    def test_the_briefing_date_is_flagged_and_the_event_date_is_not(self):
        self.assertEqual(unsupported_dates('2026년 11월 28일, 윤리심판원이 의결했습니다.', ARTICLE), ['2026년 11월 28일'])
        self.assertEqual(unsupported_dates('2026년 11월 27일, 윤리심판원이 의결했습니다.', ARTICLE), [])
        self.assertEqual(unsupported_dates('재심은 60일 이내에 신청합니다.', ARTICLE), [])         # durations are not dates
        self.assertEqual(unsupported_dates('2026년\u202f11월\u202f28일, 의결했습니다.', ARTICLE), ['2026년\u202f11월\u202f28일'])

    def test_a_wrong_date_is_dropped_where_that_leaves_a_sentence(self):
        body, dropped = scrub_dates('2026년 11월 28일, 윤리심판원이 의결했습니다. 11월 27일에 재심을 요구했습니다.', ARTICLE)
        self.assertEqual(body, '윤리심판원이 의결했습니다. 11월 27일에 재심을 요구했습니다.')
        self.assertEqual(dropped, ['2026년 11월 28일,'])
        body, dropped = scrub_dates('윤리심판원이 11월 28일에 의결했습니다.', ARTICLE)
        self.assertEqual((body, dropped), ('윤리심판원이 의결했습니다.', ['11월 28일에']))
        body, dropped = scrub_dates('회의는 2026년\u202f12월\u202f01일 고양시에서 열렸습니다.', ARTICLE)
        self.assertEqual((body, dropped), ('회의는 고양시에서 열렸습니다.', ['2026년\u202f12월\u202f01일']))

    def test_a_date_that_cannot_be_dropped_cleanly_is_left_for_the_caller(self):
        text = '11월 28일까지 신청해야 합니다. 11월 28일은 일요일입니다.'
        self.assertEqual(scrub_dates(text, ARTICLE), (text, []))                  # never a mangled sentence
        self.assertEqual(len(unsupported_dates(text, ARTICLE)), 2)               # ...and still reported

    def test_nothing_is_changed_when_every_date_is_supported(self):
        text = '2026년 11월 27일, 윤리심판원이 의결했습니다.'
        self.assertEqual(scrub_dates(text, ARTICLE), (text, []))
        self.assertEqual(describe_dates(ARTICLE), '11월 27일')
        self.assertEqual(describe_dates('발행 2026-11-27\n날짜 없음'), '없음')


class PublicationGuards(unittest.TestCase):
    def test_bad_quote_feedback_is_specific_and_still_blocks(self):
        writer = Mock()
        writer.json.return_value = dict(score=30, facts_ok=False, findings=[dict(
            script_quote='없는 대본 문장', source_quote='없는 원문 문장', reason='주장')])
        with self.assertRaises(RuntimeError):
            review(writer, '실제 대본입니다.', '실제 원문입니다.')
        correction_prompt = writer.json.call_args_list[1].args[0]
        self.assertIn('findings[0].script_quote', correction_prompt)
        self.assertIn('findings[0].source_quote', correction_prompt)

    def test_review_prompt_ends_with_one_complete_output_shape(self):
        # 2026-11-20: a passing review was rejected only because the model returned the rubric's base shape and
        # left out the separately described `editorial` object; the retry then hit the budget.
        writer = Mock()
        writer.json.return_value = dict(score=98, facts_ok=True, dates_ok=True, balance_ok=True, safety_ok=True,
                                        issues=[], findings=[], editorial=dict(
                                            question_quote='', explanation_quote='', payoff_quote='', source_quote='',
                                            question_answered=False, adds_understanding=False,
                                            non_repetitive=False, reason='x'))
        review(writer, '대본입니다.', '원문입니다.')
        script_prompt = writer.json.call_args.args[0]
        tail = script_prompt[script_prompt.rindex('[최종 출력 형식]'):]
        for key in ('score', 'facts_ok', 'dates_ok', 'balance_ok', 'safety_ok', 'issues', 'findings', 'editorial'):
            self.assertIn(key, tail)
        self.assertNotIn('source_checks', tail)               # only when overseas sources are in the bundle
        review(writer, '제목', '원문입니다.', kind='title')
        title_tail = writer.json.call_args.args[0]
        title_tail = title_tail[title_tail.rindex('[최종 출력 형식]'):]
        self.assertNotIn('editorial', title_tail)             # titles are not held to the story structure
        bundle = dict(sources=[dict(language='ko'), dict(language='en')])
        review(writer, '대본입니다.', '원문입니다.', source_bundle=bundle)
        overseas = writer.json.call_args.args[0]
        self.assertIn('source_checks', overseas[overseas.rindex('[최종 출력 형식]'):])

    def test_partial_reviews_cannot_authorize_publication(self):
        passing = dict(score=100, facts_ok=True, dates_ok=True, balance_ok=True,
                       safety_ok=True, issues=[])
        for count in (0, 1, 2, 3, 5):
            self.assertFalse(publication_reviews_ok(dict(quality=[passing]*count, title_review=passing)))
        self.assertTrue(publication_reviews_ok(dict(quality=[passing]*4, title_review=passing)))
        self.assertFalse(publication_reviews_ok(dict(quality=[passing]*4)))

    def test_unsupported_review_never_triggers_repair(self):
        report = dict(score=30, facts_ok=False, dates_ok=True, balance_ok=True,
                      safety_ok=True, issues=['pretrained claim'], findings=[])
        writer = Mock()
        writer.json.return_value = report
        with self.assertRaises(RuntimeError):
            review(writer, '이재명 대통령은 제안했습니다.', '이재명 대통령은 제안했습니다.')
        self.assertEqual(writer.json.call_count, 2)

    def test_review_quotes_must_exist_in_both_inputs(self):
        report = dict(score=30, facts_ok=False, findings=[dict(
            script_quote='유엔 사무국', source_quote='유엔사와 협의', reason='기관이 변경됨')])
        self.assertTrue(grounded(report, '유엔 사무국과 조사', '유엔사와 협의 중입니다.'))
        self.assertFalse(grounded(report, '유엔군사령부와 조사', '유엔사와 협의 중입니다.'))

    def test_missing_or_unsafe_review_never_passes(self):
        report = dict(score=100, facts_ok=True, dates_ok=True, balance_ok=True, safety_ok=True, issues=[])
        self.assertTrue(accepted(report))
        for field in report:
            copy = dict(report)
            del copy[field]
            self.assertFalse(accepted(copy))
        self.assertFalse(accepted({**report, 'safety_ok': False}))
        self.assertFalse(accepted({**report, 'score': 94}))

    def test_dmz_policy(self):
        self.assertTrue(blocked('DMZ 국제 영화제 예산 논란'))
        self.assertFalse(blocked('DMZ 평화 회담'))

    def test_uncertain_upload_reservation_blocks_second_insert(self):
        ledger = object.__new__(Ledger)
        ledger.get = Mock(return_value=({'status':'reserved'}, 'sha'))
        ledger.put = Mock()
        with self.assertRaises(RuntimeError):
            ledger.reserve('longform-2026-09-22', 'digest')
        ledger.put.assert_not_called()

    def test_reservation_failure_prevents_upload(self):
        ledger = object.__new__(Ledger)
        ledger.get = Mock(return_value=None)
        ledger.put = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            ledger.reserve('longform-2026-09-22', 'digest')

    def test_hook_narration_is_preserved_without_source_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'script.md'
            path.write_text('## 0:50–1:45 | 핵심 1\n[SHORTS_HOOK] 첫 문장은 음성에 반드시 포함됩니다.\n[화면 출처 텍스트: 매체 | URL]', encoding='utf-8')
            chunks = clean_script(path)
        self.assertEqual(chunks, [('핵심 1','첫 문장은 음성에 반드시 포함됩니다.')])

    def test_short_sentences_are_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'script.md'
            path.write_text('## 4:20–5:00 | 요약 + 예고\n첫째. 아직 미정입니다. 후속 발표를 확인하겠습니다.', encoding='utf-8')
            chunks = clean_script(path)
        self.assertEqual(' '.join(text for _, text in chunks),
                         '첫째. 아직 미정입니다. 후속 발표를 확인하겠습니다.')


if __name__ == '__main__':
    unittest.main()


class UnsupportedClaimFindings(unittest.TestCase):
    """2026-12-03..08: the commonest real finding ("the script says X, the article says nothing like it") has no
    article sentence to quote. It was rejected as ungrounded, twice, and the attempt was abandoned."""

    SCRIPT = '정부는 내일 추가 발표를 하겠다고 밝혔습니다. 국회는 예산안을 심사했습니다.'
    SOURCE = '국회는 예산안을 심사했다. 여야는 공방을 벌였다. 정부는 입장을 내지 않았다.'

    def report(self, script_quote='정부는 내일 추가 발표를 하겠다고 밝혔습니다.', source_quote=''):
        return dict(score=60, facts_ok=False, dates_ok=True, balance_ok=True, safety_ok=True, issues=['x'],
                    findings=[dict(script_quote=script_quote, source_quote=source_quote, reason='원문에 없는 예고')])

    def test_a_finding_with_no_source_quote_is_grounded_when_the_script_quote_is_literal(self):
        self.assertEqual(grounding_errors(self.report(), self.SCRIPT, self.SOURCE), [])
        self.assertEqual(grounding_errors(self.report(source_quote=None), self.SCRIPT, self.SOURCE), [])

    def test_the_script_quote_must_still_be_literal(self):
        errors = grounding_errors(self.report(script_quote='대본에 없는 문장입니다.'), self.SCRIPT, self.SOURCE)
        self.assertEqual(len(errors), 1)
        self.assertIn('script_quote', errors[0])

    def test_a_made_up_source_quote_is_still_rejected(self):
        errors = grounding_errors(self.report(source_quote='원문에 없는 구절입니다.'), self.SCRIPT, self.SOURCE)
        self.assertEqual(len(errors), 1)
        self.assertIn('source_quote', errors[0])

    def test_a_source_quote_joined_by_an_ellipsis_counts_when_every_piece_is_literal(self):
        joined = '국회는 예산안을 심사했다. … 정부는 입장을 내지 않았다.'
        self.assertEqual(grounding_errors(self.report(source_quote=joined), self.SCRIPT, self.SOURCE), [])
        invented = '국회는 예산안을 심사했다. … 지어낸 구절입니다'
        self.assertTrue(grounding_errors(self.report(source_quote=invented), self.SCRIPT, self.SOURCE))

    def test_a_failing_review_without_any_finding_is_still_rejected(self):
        report = dict(self.report(), findings=[])
        self.assertTrue(grounding_errors(report, self.SCRIPT, self.SOURCE))

    def test_the_review_goes_on_to_repair_instead_of_giving_up(self):
        writer = Mock()
        writer.json.return_value = dict(self.report(), editorial=dict(
            question_sentence=1, explanation_sentence=2, payoff_sentence=2, source_quote='',
            question_answered=True, adds_understanding=True, non_repetitive=True, reason='x'))
        result = review(writer, self.SCRIPT, self.SOURCE)
        self.assertEqual(writer.json.call_count, 1)
        self.assertEqual(result['findings'][0]['source_quote'], '')
        self.assertFalse(accepted(result))                        # the claim itself still blocks the script

    def test_the_rubric_tells_the_reviewer_how_to_report_it_and_what_is_not_an_error(self):
        self.assertIn('source_quote는 빈 문자열', RUBRIC)
        self.assertIn('브리핑 기준일', RUBRIC)                     # the hook's own date is not a date error
        self.assertIn('확인 예고는 사실 주장이 아니므로', RUBRIC)      # "내일은 ~를 확인하겠습니다" is not a factual claim


class TitleStep(unittest.TestCase):
    def ask(self, answer):
        from longform_system.daily import write_title
        writer = Mock()
        writer.ask.return_value = answer
        story = dict(headline='예산안', sources=[dict(name='연합', published='2026-12-02T00:00:00+09:00', url='https://e.org/1',
                                                       title='제목', body='본문입니다.', language='ko')])
        with patch('longform_system.daily.evidence', return_value='근거'):
            return write_title(writer, story)

    def test_the_model_title_is_cleaned_before_it_is_used(self):
        self.assertEqual(self.ask('5분 브리핑] 여야, 내년 예산 4조1천억 순증'), '[5분 브리핑] 여야, 내년 예산 4조1천억 순증')

    def test_a_multi_line_answer_is_refused_not_flattened_into_one_line(self):
        with self.assertRaises(RuntimeError):
            self.ask('[5분 브리핑] 여야 예산안 처리\n이 제목은 예산안을 다룹니다.')

    def test_a_title_outside_10_to_55_characters_is_refused(self):
        for answer in ('짧다', '가' * 60):
            with self.assertRaises(RuntimeError):
                self.ask(answer)
