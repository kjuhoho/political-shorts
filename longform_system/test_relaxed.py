"""2026-12-10 (owner): "영상 점수가 낮아도 무조건 올라가야 해". The last-chance attempt publishes whatever the style score,
as long as the text is safe; the reviewer's named sentences are deleted, never rewritten."""
import inspect
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from . import daily, youtube_upload
from .daily import generate, is_relaxed, looked_at, prune
from .guards import UNGROUNDED, accepted, publication_reviews_ok, relaxed_accepted, safety_review, validate
from .test_editorial import passing
from .test_visuals import stories

KST = ZoneInfo('Asia/Seoul')
ROOT = Path(__file__).resolve().parents[1]


def low(**changes):
    """A review that fails the 95-point bar for style only."""
    return dict(passing(), score=70, balance_ok=False, editorial_ok=False, **changes)


class TheLastChanceBar(unittest.TestCase):
    def test_only_the_safety_flag_decides(self):
        self.assertTrue(relaxed_accepted(low()))
        self.assertTrue(relaxed_accepted(dict(low(), facts_ok=False, dates_ok=False, issues=['x'])))
        self.assertTrue(relaxed_accepted(dict(safety_ok=True)))
        for report in (dict(low(), safety_ok=False), dict(low(), safety_ok='true'), {}, None, [], 'ok'):
            self.assertFalse(relaxed_accepted(report), report)
        self.assertFalse(accepted(low()))                                       # while the normal bar still refuses it

    def test_a_marked_attempt_may_publish_low_scores_and_an_unmarked_one_may_not(self):
        meta = dict(quality=[low()] * 4, title_review=low())
        self.assertFalse(publication_reviews_ok(meta))
        self.assertTrue(publication_reviews_ok(dict(meta, relaxed_attempt=True)))
        for marker in ('true', 1, None, 'yes'):                                 # only the boolean the program sets counts
            self.assertFalse(publication_reviews_ok(dict(meta, relaxed_attempt=marker)), marker)

    def test_a_marked_attempt_still_needs_four_safe_reviews_and_a_safe_title(self):
        base = dict(relaxed_attempt=True)
        self.assertFalse(publication_reviews_ok(dict(base, quality=[low()] * 3, title_review=low())))
        self.assertFalse(publication_reviews_ok(dict(base, quality=[low()] * 5, title_review=low())))
        self.assertFalse(publication_reviews_ok(dict(base, quality=[low()] * 4)))
        self.assertFalse(publication_reviews_ok(dict(base, quality=[low()] * 4, title_review=dict(low(), safety_ok=False))))
        self.assertFalse(publication_reviews_ok(dict(base, quality=[low(), low(), low(), dict(low(), safety_ok=False)],
                                                     title_review=low())))
        self.assertTrue(publication_reviews_ok(dict(base, quality=[passing()] * 4, title_review=passing())))


class WhichAttemptsAreLastChance(unittest.TestCase):
    def at(self, hour):
        return datetime(2026, 12, 10, hour, 30, tzinfo=KST)

    def test_the_first_attempt_keeps_the_full_bar_by_day(self):
        self.assertFalse(is_relaxed('generation-2026-12-10', self.at(13)))
        self.assertFalse(is_relaxed('', self.at(13)))                           # a manual run

    def test_the_second_and_third_attempt_are_last_chance(self):
        self.assertTrue(is_relaxed('retry-2026-12-10', self.at(13)))
        self.assertTrue(is_relaxed('retry2-2026-12-10', self.at(13)))

    def test_anything_started_at_8pm_or_later_is_last_chance(self):
        self.assertFalse(is_relaxed('generation-2026-12-10', self.at(19)))
        self.assertTrue(is_relaxed('generation-2026-12-10', self.at(20)))
        self.assertTrue(is_relaxed('', self.at(23)))

    def test_a_manual_run_can_ask_for_it(self):
        self.assertTrue(is_relaxed('', self.at(13), 'true'))
        self.assertTrue(is_relaxed('', self.at(13), 'True'))
        self.assertFalse(is_relaxed('', self.at(13), 'false'))
        self.assertFalse(is_relaxed('', self.at(13), ''))


TEXT = '첫째 문장입니까? 둘째는 확인된 사실입니다. 셋째는 지어낸 이유입니다. 넷째도 지어낸 결론입니다.'


def finding(*quotes, **changes):
    return dict(score=70, facts_ok=False, dates_ok=True, balance_ok=True, safety_ok=True, issues=['x'],
                findings=[dict(script_quote=q, source_quote='', reason=f'원문에 없음: {q[:5]}') for q in quotes], **changes)


class DeletingWhatTheReviewerNamed(unittest.TestCase):
    def test_the_named_sentences_are_deleted_and_nothing_is_rewritten(self):
        self.assertEqual(prune([TEXT], finding('셋째는 지어낸 이유입니다.')),
                         ['첫째 문장입니까? 둘째는 확인된 사실입니다. 넷째도 지어낸 결론입니다.'])
        self.assertEqual(prune([TEXT], finding('지어낸 이유', '지어낸 결론')), ['첫째 문장입니까? 둘째는 확인된 사실입니다.'])

    def test_the_numbers_run_across_all_the_parts_like_the_reviewers(self):
        parts = ['가 문장입니다. 나 문장입니다.', '다 문장입니다. 라 문장입니다.']
        self.assertEqual(prune(parts, finding('다 문장입니다.')), ['가 문장입니다. 나 문장입니다.', '라 문장입니다.'])
        self.assertEqual(prune(parts, finding('나 문장입니다.', '라 문장입니다.')), ['가 문장입니다.', '다 문장입니다.'])

    def test_nothing_is_pruned_when_no_sentence_can_be_pinned_down_or_a_part_would_be_empty(self):
        self.assertIsNone(prune([TEXT], finding()))
        self.assertIsNone(prune([TEXT], finding('대본에 없는 구절입니다')))
        self.assertIsNone(prune(['한 문장뿐입니다.', '다른 문장입니다.'], finding('한 문장뿐입니다.')))


def run(relaxed, review, json_answer=None, validate_mock=None, story_list=None, hook_head=None):
    """generate() over three fake issues. Sections are '<label>사실N입니다.' sentences; `review` decides each verdict."""
    def ask(prompt, limit):
        if '기계 검사 오류' in prompt:                                           # the one repair a mechanical error gets
            return '고친 문장입니다.'
        if '지적을 전부 수정하라' in prompt:                                    # the whole-section repair keeps its length
            return ' '.join(f'다시{k}입니다.' for k in range(1, int(re.search(r'약 (\d+)어절', prompt)[1]) + 1))
        label = re.search(r"지금은 '(.+?)' 본문만", prompt)[1].replace(' ', '')
        n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
        text = ' '.join(f'{label}사실{k}입니다.' for k in range(1, n + 1))
        return f'{hook_head} {text}' if hook_head and label == '훅' else text

    def answer(prompt, limit):
        if '안전한지만 판단하라' in prompt:                                       # the safety-only check of a last-chance attempt
            return dict(safety_ok=(json_answer or {}).get('safety_ok', True), reason='ok')
        if '"hook"' in prompt:                                                # the four-section framing rewrite
            return {key: ' '.join(f'{key}고침{k}입니다.' for k in range(1, words + 1))
                    for key, words in (('hook', 34), ('context', 51), ('implications', 85), ('outro', 69))}
        return json_answer or {}

    writer = Mock()
    writer.ask.side_effect = ask
    writer.json.side_effect = answer
    with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate', validate_mock or Mock()) as checker, \
            patch('longform_system.daily.review', side_effect=review):
        script, reports = generate(writer, story_list or stories(), Path(tmp) / 'script.md', relaxed=relaxed)
    return script, reports, writer, checker


class AnIssueThatNeverReachesNinetyFive(unittest.TestCase):
    def sequence(self, *outcomes):
        """Verdicts for issue 1 in call order (then everything passes); a kind of review other than 'script' passes."""
        state = dict(n=0)

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'script' and source_bundle and source_bundle['headline'] == '이슈 0':      # issue 1, whatever its text is now
                outcome = outcomes[state['n']] if state['n'] < len(outcomes) else passing()
                state['n'] += 1
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            return passing()

        return review, state

    def test_a_normal_attempt_still_gives_up_after_one_repair(self):
        review, _ = self.sequence(finding('핵심1사실5입니다.'), finding('고침5.'))
        with self.assertRaisesRegex(RuntimeError, 'Issue 1 failed 95-point review'):
            run(False, review, {'5': '고침5.'})

    def test_a_last_chance_attempt_deletes_the_sentence_still_named_and_publishes(self):
        review, state = self.sequence(finding('핵심1사실5입니다.'), finding('고침5.'), passing())
        script, reports, _, _ = run(True, review, {'5': '고침5.'})
        issue = script.split('## ')[3]
        self.assertNotIn('고침5.', issue)                                         # deleted, not rewritten again
        self.assertNotIn('핵심1사실5입니다.', issue)
        self.assertIn('핵심1사실4입니다. 핵심1사실6입니다.', issue)                  # its neighbours are now adjacent, word for word
        self.assertEqual(state['n'], 3)                                          # review, review after the patch, review after the deletion
        self.assertIs(reports[0]['trimmed'], True)
        self.assertTrue(accepted(reports[0]))

    def test_deleting_is_tried_twice_and_then_the_attempt_goes_on_as_long_as_the_text_is_safe(self):
        review, state = self.sequence(finding('핵심1사실5입니다.'), finding('고침5.'), finding('핵심1사실9입니다.'),
                                      finding('핵심1사실11입니다.'))
        script, reports, _, _ = run(True, review, {'5': '고침5.'})
        self.assertEqual(state['n'], 4)
        issue = script.split('## ')[3]
        for gone in ('고침5.', '핵심1사실9입니다.'):
            self.assertNotIn(gone, issue)
        self.assertIn('핵심1사실11입니다.', issue)                                  # the third named sentence stayed: two passes only
        self.assertFalse(accepted(reports[0]))
        self.assertTrue(relaxed_accepted(reports[0]))

    def test_style_only_failures_publish_without_any_deletion(self):
        review, state = self.sequence(low(), low())
        script, reports, writer, _ = run(True, review)
        self.assertEqual(state['n'], 2)                       # the normal repair (a whole rewrite: nothing was named) and its re-review
        self.assertIn('다시1입니다.', script.split('## ')[3])    # nothing was deleted afterwards: there was nothing to name
        self.assertNotIn('trimmed', reports[0])
        self.assertFalse(accepted(reports[0]))
        self.assertTrue(all(relaxed_accepted(r) for r in reports) and len(reports) == 4)
        with self.assertRaises(RuntimeError):                                    # the same verdicts stop a normal attempt
            run(False, self.sequence(low(), low())[0])

    def test_an_issue_that_already_passed_is_never_trimmed_even_when_it_lists_findings(self):
        passed_with_notes = dict(passing(), findings=[dict(script_quote='핵심1사실5입니다.', source_quote='', reason='사소한 표현')])
        review, state = self.sequence(passed_with_notes)
        script, reports, _, _ = run(True, review)
        self.assertEqual(state['n'], 1)                                           # no repair, no deletion, no extra review
        self.assertIn('핵심1사실5입니다.', script.split('## ')[3])
        self.assertNotIn('trimmed', reports[0])

    def test_an_unsafe_issue_that_cannot_be_cleaned_still_stops_a_last_chance_attempt(self):
        review, _ = self.sequence(dict(low(), safety_ok=False), dict(low(), safety_ok=False))     # before and after the repair
        with self.assertRaisesRegex(RuntimeError, 'Issue 1 failed safety review'):
            run(True, review)

    def test_an_unsafe_sentence_can_be_deleted_and_the_attempt_goes_on(self):
        unsafe = dict(finding('핵심1사실5입니다.'), safety_ok=False)
        review, _ = self.sequence(unsafe, dict(unsafe, findings=[dict(script_quote='고침5.', source_quote='', reason='x')]), passing())
        script, reports, _, _ = run(True, review, {'5': '고침5.'})
        self.assertNotIn('고침5.', script)
        self.assertTrue(reports[0]['safety_ok'])

    def test_when_the_second_look_cannot_be_had_the_first_review_stands_marked_unreviewed(self):
        review, _ = self.sequence(finding('핵심1사실5입니다.'), finding('고침5.'), RuntimeError('Longform API budget exhausted'))
        script, reports, _, _ = run(True, review, {'5': '고침5.'})
        self.assertNotIn('고침5.', script)
        self.assertIs(reports[0]['trimmed'], True)
        self.assertIn('budget', reports[0]['unreviewed_after_trim'])
        self.assertTrue(relaxed_accepted(reports[0]))

    def test_the_script_is_validated_with_the_wider_word_range_only_in_a_last_chance_attempt(self):
        _, _, _, checker = run(True, lambda *a, **k: passing())
        self.assertTrue(checker.call_args_list and all(call.args[2] is True for call in checker.call_args_list))
        _, _, _, checker = run(False, lambda *a, **k: passing())
        self.assertTrue(all(len(call.args) < 3 or call.args[2] is False for call in checker.call_args_list))


class AFramingThatNeverReachesNinetyFive(unittest.TestCase):
    def test_framing_sentences_the_reviewer_names_are_deleted_in_a_last_chance_attempt(self):
        framing = dict(n=0)

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind != 'framing':
                return passing()
            framing['n'] += 1
            if framing['n'] == 1:
                return finding('훅사실3입니다.')
            if framing['n'] == 2:
                return finding('고친 훅입니다.')
            return passing()

        script, reports, _, _ = run(True, review, {'3': '고친 훅입니다.'})
        self.assertEqual(framing['n'], 3)
        self.assertNotIn('고친 훅입니다.', script)
        self.assertIn('훅사실2입니다. 훅사실4입니다.', script)
        self.assertIs(reports[3]['trimmed'], True)
        with self.assertRaisesRegex(RuntimeError, 'Framing failed 95-point review'):
            framing['n'] = 0
            run(False, review, {'3': '고친 훅입니다.'})

    def test_style_only_framing_failures_publish_in_a_last_chance_attempt_and_stop_a_normal_one(self):
        def review(w, text, sources, kind='script', source_bundle=None):
            return low() if kind == 'framing' else passing()

        script, reports, _, _ = run(True, review)
        self.assertEqual(len(reports), 4)
        self.assertFalse(accepted(reports[3]))
        self.assertTrue(relaxed_accepted(reports[3]))
        with self.assertRaisesRegex(RuntimeError, 'Framing failed 95-point review'):
            run(False, review)

    def test_an_unsafe_framing_that_cannot_be_cleaned_stops_the_attempt(self):
        def review(w, text, sources, kind='script', source_bundle=None):
            return dict(low(), safety_ok=False) if kind == 'framing' else passing()

        with self.assertRaisesRegex(RuntimeError, 'Framing failed safety review'):
            run(True, review)


class TheWiderLengthRange(unittest.TestCase):
    def script(self, words):
        today = '2026년 12월 10일'
        issue = lambda n: f'## 0:00–0:00 | 핵심 {n}\n[SHORTS_HOOK] 내용입니다\n[화면 출처 텍스트: 예시 출처 | 2026-09-23 | https://example.org/{n - 1}]'
        filler = ' '.join(['말입니다'] * (words - 4 - 3 * 2))
        return '\n\n'.join([f'## 0:00–0:20 | 훅\n{today} 브리핑입니다. {filler}', '## 0:20–0:50 | 맥락\n맥락입니다', issue(1), issue(2), issue(3),
                            '## 3:30–4:20 | 시사점\n시사점입니다', '## 4:20–5:00 | 요약 + 예고\n요약입니다'])

    def check(self, words, relaxed):
        with patch('longform_system.guards.now', return_value=datetime(2026, 12, 10, 13, tzinfo=KST)):
            return validate(self.script(words), stories(), relaxed)

    def test_a_last_chance_script_may_be_shorter_after_deletions(self):
        for words in (380, 420, 459):
            self.assertEqual(self.check(words, True), words)
            with self.assertRaisesRegex(RuntimeError, 'needs 460–560'):
                self.check(words, False)
        self.assertEqual(self.check(480, False), 480)

    def test_it_still_has_a_floor_and_a_ceiling(self):
        for words in (379, 621):
            with self.assertRaisesRegex(RuntimeError, 'needs 380–620'):
                self.check(words, True)


def ungrounded(*args, **kwargs):
    raise RuntimeError(UNGROUNDED + '; refusing unsupported repair or publication')


class AReviewerThatCannotGroundItsFindings(unittest.TestCase):
    """2026-12-10: all three attempts of the day died on this error at the first issue review, before the last-chance bar
    was ever consulted. A last-chance attempt asks the safety question alone instead."""

    def writer(self, answer):
        writer = Mock()
        writer.json.return_value = answer
        return writer

    def test_the_safety_check_returns_a_report_the_last_chance_bar_can_read(self):
        report = safety_review(self.writer(dict(safety_ok=True, reason='문제 없음')), '대본', '원문')
        self.assertTrue(relaxed_accepted(report))
        self.assertFalse(accepted(report))
        self.assertTrue(report['safety_only'])
        self.assertIsNone(report['score'])
        self.assertFalse(relaxed_accepted(safety_review(self.writer(dict(safety_ok=False)), '대본', '원문')))

    def test_an_answer_without_a_verdict_is_not_a_pass(self):
        for answer in ({}, dict(safety_ok='true'), dict(safety_ok=None), [], 'ok'):
            with self.assertRaisesRegex(RuntimeError, 'no verdict'):
                safety_review(self.writer(answer), '대본', '원문')

    def test_the_check_asks_only_about_safety(self):
        writer = self.writer(dict(safety_ok=True))
        safety_review(writer, '대본 문장입니다.', '원문 자료입니다.')
        prompt = writer.json.call_args.args[0]
        self.assertIn('안전한지만 판단하라', prompt)
        self.assertIn('원문 자료입니다.', prompt)
        self.assertIn('대본 문장입니다.', prompt)
        self.assertNotIn('findings', prompt)                                   # nothing to quote, so nothing to ground

    def test_only_a_last_chance_attempt_takes_the_fallback(self):
        writer = self.writer(dict(safety_ok=True))
        with patch('longform_system.daily.review', side_effect=ungrounded):
            report = looked_at(writer, True, '대본', '원문')
            self.assertTrue(report['safety_only'])
            with self.assertRaisesRegex(RuntimeError, 'did not ground'):
                looked_at(writer, False, '대본', '원문')

    def test_any_other_failure_is_not_swallowed(self):
        writer = self.writer(dict(safety_ok=True))
        with patch('longform_system.daily.review', side_effect=RuntimeError('Groq quota reached')):
            with self.assertRaisesRegex(RuntimeError, 'quota'):
                looked_at(writer, True, '대본', '원문')

    def test_a_good_review_is_passed_through_untouched(self):
        writer = self.writer(dict(safety_ok=True))
        with patch('longform_system.daily.review', return_value=passing()) as reviewer:
            self.assertEqual(looked_at(writer, True, '대본', '원문', kind='framing'), passing())
        reviewer.assert_called_once_with(writer, '대본', '원문', kind='framing')
        writer.json.assert_not_called()

    def test_the_kind_of_review_reaches_the_fallback(self):
        writer = self.writer(dict(safety_ok=True))
        with patch('longform_system.daily.review', side_effect=ungrounded):
            looked_at(writer, True, '제목입니다', '원문', kind='title')
        self.assertIn('제목이', writer.json.call_args.args[0])

    def test_a_whole_last_chance_script_is_built_when_no_review_can_be_grounded(self):
        def review(w, text, sources, kind='script', source_bundle=None):
            return ungrounded()

        script, reports, writer, _ = run(True, review, json_answer=dict(safety_ok=True, reason='ok'))
        self.assertEqual(len(reports), 4)
        self.assertTrue(all(r['safety_only'] and relaxed_accepted(r) for r in reports))
        self.assertIn('핵심 1', script)

    def test_a_second_look_after_deleting_sentences_takes_the_fallback_too(self):
        outcomes = iter([finding('핵심1사실5입니다.'), finding('고침5.'), RuntimeError(UNGROUNDED + '; x')])

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'script' and source_bundle and source_bundle['headline'] == '이슈 0':
                outcome = next(outcomes, passing())
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            return passing()

        script, reports, _, _ = run(True, review, {'5': '고침5.'})
        self.assertNotIn('고침5.', script)
        self.assertIs(reports[0]['trimmed'], True)
        self.assertIs(reports[0]['safety_only'], True)
        self.assertNotIn('unreviewed_after_trim', reports[0])

    def test_the_framing_second_look_after_deleting_takes_the_fallback_too(self):
        framing = dict(n=0)

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind != 'framing':
                return passing()
            framing['n'] += 1
            if framing['n'] == 1:
                return finding('훅사실3입니다.')
            if framing['n'] == 2:
                return finding('고친 훅입니다.')
            return ungrounded()

        script, reports, _, _ = run(True, review, {'3': '고친 훅입니다.'})
        self.assertNotIn('고친 훅입니다.', script)
        self.assertIs(reports[3]['trimmed'], True)
        self.assertIs(reports[3]['safety_only'], True)
        self.assertNotIn('unreviewed_after_trim', reports[3])

    def test_an_unsafe_verdict_from_the_fallback_still_stops_the_attempt(self):
        def review(w, text, sources, kind='script', source_bundle=None):
            return ungrounded()

        with self.assertRaisesRegex(RuntimeError, 'Issue 1 failed safety review'):
            run(True, review, json_answer=dict(safety_ok=False, reason='혐오 표현'))

    def test_a_normal_attempt_still_stops_on_an_ungrounded_reviewer(self):
        def review(w, text, sources, kind='script', source_bundle=None):
            return ungrounded()

        with self.assertRaisesRegex(RuntimeError, 'did not ground'):
            run(False, review)

    def test_the_plain_title_review_takes_the_same_fallback_when_no_creative_title_exists(self):
        ideas = dict(accepted=[], rejected=[], pattern='질문형')
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.evidence', return_value='원문'), \
                patch('longform_system.daily.write_titles', return_value=ideas), \
                patch('longform_system.daily.review', side_effect=ungrounded):
            title, report = daily.choose_title(self.writer(dict(safety_ok=True)), stories(), '일반 제목', Path(tmp), relaxed=True)
            self.assertEqual(title, '일반 제목')
            self.assertTrue(report['safety_only'])
            with self.assertRaisesRegex(RuntimeError, 'did not ground'):
                daily.choose_title(self.writer(dict(safety_ok=True)), stories(), '일반 제목', Path(tmp), relaxed=False)

    def test_the_title_review_takes_the_same_fallback(self):
        ideas = dict(accepted=['제목 가'], rejected=[], pattern='질문형')
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.evidence', return_value='원문'), \
                patch('longform_system.daily.write_titles', return_value=ideas), \
                patch('longform_system.daily.review', side_effect=ungrounded):
            title, report = daily.choose_title(self.writer(dict(safety_ok=True)), stories(), '일반 제목', Path(tmp), relaxed=True)
            self.assertEqual(title, '제목 가')
            self.assertTrue(report['safety_only'])
            with self.assertRaisesRegex(RuntimeError, 'did not ground'):
                daily.choose_title(self.writer(dict(safety_ok=True)), stories(), '일반 제목', Path(tmp), relaxed=False)


class WiringThatTheHelpersCannotShow(unittest.TestCase):
    def test_main_decides_the_bar_from_the_attempt_and_passes_it_on(self):
        source = inspect.getsource(daily.main)
        for needle in ("key = attempt_key(ledger, day)", "ledger.reserve(key,", "relaxed = is_relaxed(key, now(), os.environ.get('LONGFORM_RELAXED', ''))",
                       "generate(writer, stories, script_path, existing, relaxed)", "choose_title(writer, stories, package.title, args.output_dir, relaxed)",
                       "relaxed_attempt=relaxed", "low, high = (180, 420) if relaxed else (240, 360)"):
            self.assertIn(needle, source)

    def test_the_upload_receipt_records_the_title_so_that_later_titles_can_differ(self):
        self.assertIn("'title': meta['title']", inspect.getsource(youtube_upload.upload))

    def test_a_manual_run_can_ask_for_the_last_chance_bar(self):
        workflow = (ROOT / '.github/workflows/daily-longform.yml').read_text(encoding='utf-8')
        self.assertRegex(workflow, r'(?m)^      relaxed:\n(?:        .*\n)*?        type: boolean\n        default: false')
        self.assertIn('LONGFORM_RELAXED: ${{ inputs.relaxed }}', workflow)


if __name__ == '__main__':
    unittest.main()
