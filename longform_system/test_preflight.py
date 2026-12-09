import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from .daily import generate
from .guards import validate_claims
from .renderer import prepare_audio
from .test_editorial import passing
from .test_visuals import stories


class PreflightTests(unittest.TestCase):
    def test_year_not_hidden_inside_number_or_korean_word(self):
        for text in ('2020년 사건', '지난2020 년 사건'):
            with self.assertRaisesRegex(RuntimeError, 'Unsupported year'):
                validate_claims(text, '번호 1202099. 기준일 2026년')
        validate_claims('2020년 사건', '2020년 당시 사건')

    def test_a_year_with_extra_digits_is_malformed(self):
        # 2026-12-02: the draft hook said "2022026년 12월 02일"; only the framing review noticed, one call later
        with self.assertRaisesRegex(RuntimeError, 'Malformed year'):
            validate_claims('2022026년 12월 02일 브리핑입니다.', '2026년 12월 02일')
        validate_claims('2026년 12월 02일 브리핑입니다.', '2026년 12월 02일')

    def test_bad_year_corrected_once_before_remaining_generation(self):
        writer = Mock()
        calls = []
        def ask(prompt, limit):
            calls.append(prompt)
            if '기계 검사 오류:' in prompt:
                return ' '.join(['설명합니다.']*93)
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ('2020년 ' if len(calls)==1 else '')+' '.join(['설명합니다.']*n)
        writer.ask.side_effect = ask
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'), patch('longform_system.daily.review', return_value=passing()):
            script,_ = generate(writer, stories(), Path(tmp)/'script.md')
            self.assertTrue((Path(tmp)/'script.preflight.json').exists())
        self.assertIn('기계 검사 오류:', calls[1])
        self.assertEqual(len(calls),8)
        self.assertNotIn('2020년',script)

    def test_unfixed_year_stops_before_other_sections(self):
        writer = Mock()
        writer.ask.return_value = '2020년 사건입니다.'
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError,'Unsupported year'):
                generate(writer,stories(),Path(tmp)/'script.md')
        self.assertEqual(writer.ask.call_count,2)

    def test_exact_audio_once_and_budget_before_calls(self):
        with patch('longform_system.renderer.make_audio',new_callable=AsyncMock) as audio, patch('longform_system.renderer.duration',side_effect=[10,12]):
            self.assertEqual(prepare_audio([('핵심 1','첫 문장'),('핵심 1','둘째 문장')],Path('.'),'voice'),22)
            self.assertEqual(audio.await_count,2)
            with self.assertRaises(ValueError):
                prepare_audio([('핵심 1','문장')]*61,Path('.'),'voice')
            self.assertEqual(audio.await_count,2)


BRIEFING = datetime(2026, 11, 28, 10, 0, tzinfo=timezone(timedelta(hours=9)))


def dated_stories():
    """Articles published 11/27 that name the 27th; the briefing is made on the 28th."""
    items = stories()
    for story in items:
        for source in story['sources']:
            source.update(published='2026-11-27T19:13:08+09:00', body='윤리심판원은 27일 중징계를 의결했다. 이날 결과가 나왔다.')
    return items


class IssueDateTests(unittest.TestCase):
    def run_generate(self, ask):
        calls = []
        writer = Mock()
        def record(prompt, limit):
            calls.append(prompt)
            return ask(prompt, len(calls))
        writer.ask.side_effect = record
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.now', return_value=BRIEFING), \
                patch('longform_system.daily.validate'), patch('longform_system.daily.review', return_value=passing()):
            script, _ = generate(writer, dated_stories(), Path(tmp)/'script.md')
            files = sorted(path.name for path in Path(tmp).iterdir())
            dates = (Path(tmp)/'script.dates.json').read_text(encoding='utf-8') if 'script.dates.json' in files else ''
        return script, calls, files, dates

    @staticmethod
    def words(prompt):
        return ' '.join(['설명합니다.'] * int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1]))

    def test_issue_prompts_name_the_source_dates_and_never_the_briefing_date(self):
        _, calls, _, _ = self.run_generate(lambda prompt, n: self.words(prompt))
        by_label = {re.search(r"지금은 '(.+?)' 본문만", prompt)[1]: prompt for prompt in calls}
        for label in ('핵심 1', '핵심 2', '핵심 3'):
            self.assertNotIn('2026년 11월 28일', by_label[label])
            self.assertIn('자료에서 확인되는 날짜: 11월 27일', by_label[label])
        self.assertIn('2026년 11월 28일', by_label['훅'])
        self.assertIn('2026년 11월 28일', by_label['맥락'])

    def test_the_hook_opens_with_a_question_and_dates_the_briefing_not_the_event(self):
        _, calls, _, _ = self.run_generate(lambda prompt, n: self.words(prompt))
        hook = next(prompt for prompt in calls if "지금은 '훅' 본문만" in prompt)
        self.assertIn('물음 한 문장', hook)
        self.assertIn('브리핑 기준일', hook)
        self.assertIn('2026년 11월 28일', hook)

    def test_the_briefing_date_written_as_an_event_date_is_dropped_without_another_call(self):
        script, calls, files, dates = self.run_generate(
            lambda prompt, n: ('2026년 11월 28일, ' if n <= 3 else '') + self.words(prompt))
        self.assertEqual(len(calls), 7)                                  # no repair call was needed
        issue_text = '\n'.join(re.findall(r'(?ms)\| 핵심 \d\n(.*?)\n\[화면 출처', script))
        self.assertNotIn('11월 28일', issue_text)
        self.assertIn('script.dates.json', files)
        self.assertEqual(dates.count('2026년 11월 28일,'), 3)

    def test_a_date_that_cannot_be_dropped_uses_the_single_repair_with_the_supported_dates(self):
        def ask(prompt, n):
            if '기계 검사 오류:' in prompt:
                return '2026년 11월 28일, ' + ' '.join(['설명합니다.'] * 93)    # the repair repeats the mistake
            return ('11월 28일까지 신청합니다. ' if n == 1 else '') + self.words(prompt)
        script, calls, files, _ = self.run_generate(ask)
        self.assertEqual(len(calls), 8)
        self.assertIn('Unsupported date: 11월 28일까지'.split(':')[0], calls[1])
        self.assertIn('원문으로 확인되는 날짜: 11월 27일', calls[1])
        self.assertIn('script.preflight.json', files)
        self.assertNotIn('11월 28일', script.split('핵심 2')[0].split('핵심 1')[1])


class FramingLengthTests(unittest.TestCase):
    """2026-12-02: all four reviews passed, then the framing repair came back with 390 words in total and the
    script was refused at the very end (13 calls, 60k tokens, nothing published)."""

    FRAMING = ('훅', '맥락', '시사점', '요약 + 예고')

    def run_generate(self, repaired_words):
        asked, framing_texts = [], []

        def ask(prompt, limit):
            asked.append(prompt)
            if '분량만 조절하라' in prompt:
                return ' '.join(['보강합니다.'] * int(re.search(r'약 (\d+)어절', prompt)[1]))
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ' '.join(['설명합니다.'] * n)

        writer = Mock()
        writer.ask.side_effect = ask
        writer.json.return_value = dict(hook=' '.join(['짧습니다.'] * repaired_words), context=' '.join(['짧습니다.'] * repaired_words),
                                        implications=' '.join(['짧습니다.'] * repaired_words), outro=' '.join(['짧습니다.'] * repaired_words))

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'framing':
                framing_texts.append(text)
                if len(framing_texts) == 1:
                    return dict(passing(), score=45, facts_ok=False, issues=['연도 오류'], findings=[dict(
                        script_quote='설명합니다.', source_quote='확인된 원문입니다.', reason='x')])
            return passing()

        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'), \
                patch('longform_system.daily.review', side_effect=review):
            script, _ = generate(writer, stories(), Path(tmp)/'script.md')
        return script, asked, framing_texts, writer

    @staticmethod
    def words(script):
        body = re.sub(r'(?m)^##.*$|^\[화면 출처.*$', '', script).replace('[SHORTS_HOOK]', '')
        return len(body.split())

    def test_a_framing_repair_that_shrinks_the_script_is_lengthened_before_the_re_review(self):
        script, asked, framing_texts, writer = self.run_generate(repaired_words=5)
        self.assertTrue(460 <= self.words(script) <= 560, self.words(script))
        self.assertEqual(len(framing_texts), 2)                       # the lengthened sections were reviewed again
        self.assertIn('보강합니다.', framing_texts[1])
        self.assertNotIn('보강합니다.', framing_texts[0])
        lengthened = [prompt for prompt in asked if '분량만 조절하라' in prompt]
        self.assertTrue(lengthened)
        for prompt in lengthened:                                     # reviewed issue sections are never rewritten here
            self.assertTrue(any(f"'{label}' 대본" in prompt for label in self.FRAMING), prompt[:80])
        repair_prompt = writer.json.call_args.args[0]
        self.assertIn('수정하면서 분량을 줄이지 마라', repair_prompt)
        for label in self.FRAMING:                                    # the repair is told the target sizes
            self.assertRegex(repair_prompt, rf'{re.escape(label)} 현재 \d+, 목표 \d+')

    def test_a_framing_repair_of_the_right_size_costs_no_extra_call(self):
        script, asked, framing_texts, _ = self.run_generate(repaired_words=60)
        self.assertEqual(len(framing_texts), 2)
        self.assertFalse([prompt for prompt in asked if '분량만 조절하라' in prompt])
        self.assertTrue(460 <= self.words(script) <= 560, self.words(script))

    def test_an_issue_repair_that_shrinks_the_script_is_fixed_on_the_framing_sections_before_their_review(self):
        asked, framing_texts, script_reviews = [], [], []

        def ask(prompt, limit):
            asked.append(prompt)
            if '분량만 조절하라' in prompt:
                return ' '.join(['보강합니다.'] * int(re.search(r'약 (\d+)어절', prompt)[1]))
            if '지적을 전부 수정하라' in prompt:
                return ' '.join(['고쳤습니다.'] * 5)                     # the repaired issue is far shorter than its 93 words
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ' '.join(['설명합니다.'] * n)

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'framing':
                framing_texts.append(text)
                return passing()
            script_reviews.append(text)
            return dict(passing(), score=70, facts_ok=False, issues=['x'], findings=[dict(
                script_quote='설명합니다.', source_quote='확인된 원문입니다.', reason='x')]) if len(script_reviews) == 1 else passing()

        writer = Mock()
        writer.ask.side_effect = ask
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'), \
                patch('longform_system.daily.review', side_effect=review):
            script, _ = generate(writer, stories(), Path(tmp)/'script.md')
        self.assertIn('고쳤습니다.', script)
        self.assertTrue(460 <= FramingLengthTests.words(script) <= 560, FramingLengthTests.words(script))
        self.assertEqual(len(framing_texts), 1)
        self.assertIn('보강합니다.', framing_texts[0])                    # lengthened before the one framing review
        for prompt in (prompt for prompt in asked if '분량만 조절하라' in prompt):
            self.assertTrue(any(f"'{label}' 대본" in prompt for label in FramingLengthTests.FRAMING), prompt[:80])
        # the issue repair edits only the sentences the reviewer named and may not add reasons, forecasts or positions
        repairs = [prompt for prompt in asked if '지적을 전부 수정하라' in prompt]
        self.assertEqual(len(repairs), 1)
        self.assertIn('지적되지 않은 문장은 그대로 둬라', repairs[0])
        self.assertIn('삭제하거나 원문이 밝힌 사실로 바꿔라', repairs[0])
        self.assertIn('새 이유·전망·날짜·발언·입장을 보태지 마라', repairs[0])
