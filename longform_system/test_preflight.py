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
