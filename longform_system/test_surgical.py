import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from .daily import generate, surgical_repair, flagged_sentences
from .editorial import labeled, sentences
from .test_editorial import passing
from .test_visuals import stories

TEXT = '첫째 문장입니까? 둘째는 확인된 사실입니다. 셋째는 지어낸 이유입니다. 정리하면 넷째는 지어낸 결론입니다.'
SOURCE = '원문은 둘째 사실만 밝혔다.'


def report(*quotes, **editorial):
    return dict(score=70, facts_ok=False, dates_ok=True, balance_ok=True, safety_ok=True, issues=['x'],
                findings=[dict(script_quote=quote, source_quote='', reason=f'원문에 없음: {quote[:6]}') for quote in quotes],
                editorial=dict(editorial))


def repair(answer, rep, text=TEXT):
    writer = Mock()
    writer.json.return_value = answer
    return surgical_repair(writer, [text], rep, SOURCE, '2026년 12월 09일', '규칙'), writer


class SurgicalRepair(unittest.TestCase):
    def test_only_the_named_sentence_changes_and_the_others_stay_word_for_word(self):
        rebuilt, writer = repair({'3': '셋째는 원문이 밝힌 사실입니다.'}, report('셋째는 지어낸 이유입니다.'))
        self.assertEqual(rebuilt, ['첫째 문장입니까? 둘째는 확인된 사실입니다. 셋째는 원문이 밝힌 사실입니다. '
                                   '정리하면 넷째는 지어낸 결론입니다.'])
        prompt = writer.json.call_args.args[0]
        self.assertIn('[3] 셋째는 지어낸 이유입니다.  ← 다시 쓸 문장', prompt)
        self.assertIn('[2] 둘째는 확인된 사실입니다.\n', prompt)            # an unnamed sentence carries no marker
        self.assertIn('원문에 없는 이유·효과·의도·전망·평가·날짜·발언·입장을 보태지 마라', prompt)

    def test_the_numbers_in_the_prompt_are_the_numbers_the_reviewer_saw(self):
        _, writer = repair({'3': '고침.'}, report('셋째는 지어낸 이유입니다.'))
        prompt = writer.json.call_args.args[0]
        for number, sentence in enumerate(sentences(TEXT), 1):
            self.assertIn(f'[S{number}] {sentence}', labeled(TEXT))
            self.assertIn(f'[{number}] {sentence}', prompt)

    def test_a_sentence_without_a_role_may_be_deleted(self):
        rebuilt, _ = repair({'3': ''}, report('셋째는 지어낸 이유입니다.'))
        self.assertEqual(rebuilt, ['첫째 문장입니까? 둘째는 확인된 사실입니다. 정리하면 넷째는 지어낸 결론입니다.'])

    def test_a_question_explanation_or_answer_sentence_is_rewritten_never_deleted(self):
        rep = report('정리하면 넷째는 지어낸 결론입니다.', question_sentence=1, explanation_sentence=2, payoff_sentence=4)
        rebuilt, writer = repair({'4': ''}, rep)
        self.assertIsNone(rebuilt)                                     # the caller falls back to a whole rewrite
        self.assertIn('[4]=답', writer.json.call_args.args[0])
        rebuilt, _ = repair({'4': '정리하면 둘째 사실이 확인됐습니다.'}, rep)
        self.assertTrue(rebuilt[0].endswith('정리하면 둘째 사실이 확인됐습니다.'))

    def test_several_sentences_are_patched_in_one_call(self):
        rebuilt, writer = repair({'3': '고침 셋.', '4': '고침 넷.'},
                                 report('셋째는 지어낸 이유입니다.', '정리하면 넷째는 지어낸 결론입니다.'))
        self.assertEqual(rebuilt, ['첫째 문장입니까? 둘째는 확인된 사실입니다. 고침 셋. 고침 넷.'])
        self.assertEqual(writer.json.call_count, 1)

    def test_a_quote_inside_a_sentence_or_spanning_it_points_at_that_sentence(self):
        sentence_list = sentences(TEXT)
        self.assertEqual(sorted(flagged_sentences(sentence_list, report('지어낸 이유'))), [3])
        self.assertEqual(sorted(flagged_sentences(sentence_list, report('둘째는 확인된 사실입니다. 셋째는 지어낸 이유입니다.'))), [2, 3])
        self.assertEqual(flagged_sentences(sentence_list, report('대본에 없는 구절입니다')), {})
        self.assertEqual(flagged_sentences(sentence_list, report('[S3] 지어낸 이유')).keys(), {3})   # a copied label is ignored

    def test_the_whole_text_is_rewritten_instead_when_a_patch_cannot_work(self):
        for rep, answer in ((report(), {}),                                              # nothing is named
                            (report('대본에 없는 구절입니다'), {'3': 'x'}),                  # the quote matches no sentence
                            (report('셋째는 지어낸 이유입니다.'), {}),                       # the model skipped the sentence
                            (report('셋째는 지어낸 이유입니다.'), {'3': 7}),                 # the model returned a non-string
                            (report('셋째는 지어낸 이유입니다.'), {'9': '고침.'})):          # wrong number
            rebuilt, _ = repair(answer, rep)
            self.assertIsNone(rebuilt, (rep, answer))

    def test_when_most_of_the_text_is_named_it_is_not_patched(self):
        text = ' '.join(f'문장{n}입니다.' for n in range(1, 15))
        rep = report(*(f'문장{n}입니다.' for n in range(1, 9)))                          # 8 of 14 named
        rebuilt, writer = repair({str(n): '고침.' for n in range(1, 9)}, rep, text)
        self.assertIsNone(rebuilt)
        writer.json.assert_not_called()

    def test_sentences_are_numbered_across_several_parts(self):
        writer = Mock()
        writer.json.return_value = {'3': '고친 둘째 부분 첫 문장.'}
        rebuilt = surgical_repair(writer, ['가 문장입니다. 나 문장입니다.', '다 문장입니다. 라 문장입니다.'],
                                  report('다 문장입니다.'), SOURCE, '2026년 12월 09일', '규칙')
        self.assertEqual(rebuilt, ['가 문장입니다. 나 문장입니다.', '고친 둘째 부분 첫 문장. 라 문장입니다.'])


class IssueRepairUsesThePatch(unittest.TestCase):
    """2026-12-09: the whole-section repair fixed the named sentence and added two unsupported ones."""

    def run_generate(self, finding_quote):
        asked, reviews = [], []

        def ask(prompt, limit):
            asked.append(prompt)
            if '지적을 전부 수정하라' in prompt:                                   # the whole-section rewrite keeps its length
                return ' '.join(f'다시{k}입니다.' for k in range(1, int(re.search(r'약 (\d+)어절', prompt)[1]) + 1))
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ' '.join(f'사실{k}입니다.' for k in range(1, n + 1))

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'script':
                reviews.append(text)
                if len(reviews) == 1:
                    return dict(passing(), score=70, facts_ok=False, issues=['x'], findings=[dict(
                        script_quote=finding_quote, source_quote='', reason='원문에 없는 문장')])
            return passing()

        writer = Mock()
        writer.ask.side_effect = ask
        writer.json.return_value = {'5': '원문이 밝힌 사실입니다.'}
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'), \
                patch('longform_system.daily.review', side_effect=review):
            script, _ = generate(writer, stories(), Path(tmp) / 'script.md')
        return script, asked, writer, reviews

    def test_the_named_sentence_is_replaced_and_the_rest_of_the_issue_is_untouched(self):
        script, asked, writer, reviews = self.run_generate('사실5입니다.')
        sections = {part.split('\n', 1)[0].split('|')[-1].strip(): part for part in script.split('## ')[1:]}
        self.assertIn('원문이 밝힌 사실입니다.', sections['핵심 1'])
        self.assertNotIn('사실5입니다.', sections['핵심 1'])
        self.assertIn('사실6입니다.', sections['핵심 1'])                       # the neighbours are word for word
        self.assertIn('사실5입니다.', sections['핵심 2'])                       # other issues were never touched
        self.assertFalse([prompt for prompt in asked if '지적을 전부 수정하라' in prompt])
        self.assertEqual(len(reviews), 4)                                      # 3 issues + the re-review of the patched one

    def test_a_finding_that_names_no_sentence_falls_back_to_the_whole_rewrite(self):
        script, asked, writer, _ = self.run_generate('대본에 없는 구절입니다')
        self.assertTrue([prompt for prompt in asked if '지적을 전부 수정하라' in prompt])
        writer.json.assert_not_called()


class FramingRepairUsesThePatch(unittest.TestCase):
    def test_the_named_framing_sentence_is_replaced_and_the_other_framing_text_is_kept(self):
        framing_texts = []

        def ask(prompt, limit):
            label = re.search(r"지금은 '(.+?)' 본문만", prompt)[1].replace(' ', '')
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ' '.join(f'{label}사실{k}입니다.' for k in range(1, n + 1))

        def review(w, text, sources, kind='script', source_bundle=None):
            if kind == 'framing':
                framing_texts.append(text)
                if len(framing_texts) == 1:
                    return dict(passing(), score=70, facts_ok=False, issues=['x'], findings=[dict(
                        script_quote='훅사실3입니다.', source_quote='', reason='원문에 없는 문장')])
            return passing()

        writer = Mock()
        writer.ask.side_effect = ask
        writer.json.return_value = {'3': '훅이 고친 사실입니다.'}
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'),                 patch('longform_system.daily.review', side_effect=review):
            script, _ = generate(writer, stories(), Path(tmp) / 'script.md')
        self.assertEqual(writer.json.call_count, 1)
        self.assertIn('← 다시 쓸 문장', writer.json.call_args.args[0])         # the patch prompt, not the four-section rewrite
        self.assertNotIn('"hook"', writer.json.call_args.args[0])
        self.assertIn('훅이 고친 사실입니다.', script)
        self.assertNotIn('훅사실3입니다.', script)
        self.assertIn('훅사실2입니다.', script)                                  # neighbours word for word
        self.assertIn('맥락사실10입니다.', script)                                # the other framing sections are untouched
        self.assertEqual(len(framing_texts), 2)                                  # and the patched frame was reviewed again
        self.assertIn('훅이 고친 사실입니다.', framing_texts[1])


if __name__ == '__main__':
    unittest.main()
