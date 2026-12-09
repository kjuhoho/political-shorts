import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from .editorial import audit, GENERATION_ORDER, sentences, labeled, asking, direction
from .guards import accepted,review
from .daily import generate,SECTIONS
from .test_visuals import stories
from .visuals import plan

TEXT = '왜 조건이 다른가요? 쉽게 말하면 적용 범위가 다릅니다. 그래서 대상부터 확인해야 합니다.'
SOURCE = '적용 범위가 다르므로 대상 여부를 확인해야 한다.'


def passing():
    return dict(score=98,facts_ok=True,dates_ok=True,balance_ok=True,safety_ok=True,
                issues=[],findings=[],editorial=dict(question_quote='왜 조건이 다른가요?',
                explanation_quote='쉽게 말하면 적용 범위가 다릅니다.',
                payoff_quote='그래서 대상부터 확인해야 합니다.',source_quote=SOURCE,
                question_answered=True,adds_understanding=True,non_repetitive=True,reason='조건과 답을 설명함'))


class EditorialTests(unittest.TestCase):
    def test_literal_proof_and_empty_payoff_fail(self):
        report=passing()
        self.assertEqual(audit(report,TEXT,SOURCE),[])
        self.assertTrue(accepted(report))
        report['editorial']['payoff_quote']=''
        self.assertEqual(audit(report,TEXT,SOURCE),[])
        self.assertFalse(accepted(report))
        report['editorial']['source_quote']='실제로 존재하지 않는 인용입니다'
        self.assertTrue(audit(report,TEXT,SOURCE))

    def test_factual_success_does_not_mask_boring_script(self):
        report=passing()
        report['editorial']['adds_understanding']=False
        writer=Mock()
        writer.json.return_value=report
        result=review(writer,TEXT,SOURCE)
        self.assertFalse(accepted(result))
        self.assertEqual(writer.json.call_count,1)
        self.assertTrue(result['facts_ok'])

    def test_title_does_not_require_longform_story_structure(self):
        writer=Mock()
        value=passing()
        value.pop('editorial')
        writer.json.return_value=value
        self.assertTrue(accepted(review(writer,'제목',SOURCE,kind='title')))

    def test_core_first_with_same_seven_writing_calls(self):
        writer=Mock()
        prompts=[]
        def ask(prompt,limit):
            prompts.append(prompt)
            n=int(re.search(r'본문만 공백 기준 (\d+)어절',prompt)[1])
            return ' '.join(['설명합니다.']*n)
        writer.ask.side_effect=ask
        with tempfile.TemporaryDirectory() as tmp,patch('longform_system.daily.validate'),patch('longform_system.daily.review',return_value=passing()):
            script,_=generate(writer,stories(),Path(tmp)/'script.md')
        self.assertEqual(len(prompts),7)
        for prompt,i in zip(prompts,GENERATION_ORDER):
            self.assertIn("지금은 '"+SECTIONS[i][1]+"'",prompt)
        self.assertIn('설명합니다.',prompts[3])
        self.assertEqual(script.count('[SHORTS_HOOK]'),3)

    def test_explanation_foreground_is_verbatim(self):
        line='쉽게 말하면 적용 조건을 먼저 확인해야 합니다.'
        board=plan([('핵심 1','첫 문장입니다.'),('핵심 1',line)],stories())
        row=board['scenes'][1]
        self.assertEqual(row['kind'],'explanation')
        self.assertEqual(row['explanation'],line)
        self.assertEqual(row['visual_priority'],'foreground')


def numbered(question=1, explanation=2, payoff=3, source_quote='', **flags):
    """What the reviewer returns now: sentence numbers instead of quotes it has to copy."""
    value = passing()
    value['editorial'] = dict(question_sentence=question, explanation_sentence=explanation, payoff_sentence=payoff,
                              source_quote=source_quote, question_answered=True, adds_understanding=True,
                              non_repetitive=True, reason='조건과 답을 설명함')
    value['editorial'].update(flags)
    return value


class SentenceSelection(unittest.TestCase):
    """2026-11-28..12-01: the reviewer returned empty quotes ("원문에 물음이 없다") for scripts that did explain."""

    def test_reader_and_audit_share_one_numbering(self):
        text = '[훅]\n첫째입니다. 둘째입니까? 셋째입니다!\n\n[맥락]\n넷째입니다.'
        self.assertEqual(sentences(text), ['첫째입니다.', '둘째입니까?', '셋째입니다!', '넷째입니다.'])
        self.assertEqual(labeled(text), '[훅]\n[S1] 첫째입니다. [S2] 둘째입니까? [S3] 셋째입니다!\n[맥락]\n[S4] 넷째입니다.')
        self.assertEqual(sentences('이 비율은 3.5%입니다. 다음입니다.'), ['이 비율은 3.5%입니다.', '다음입니다.'])

    def test_chosen_numbers_become_the_exact_sentences(self):
        report = numbered()
        self.assertEqual(audit(report, TEXT, SOURCE), [])
        item = report['editorial']
        self.assertEqual((item['question_quote'], item['explanation_quote'], item['payoff_quote']),
                         ('왜 조건이 다른가요?', '쉽게 말하면 적용 범위가 다릅니다.', '그래서 대상부터 확인해야 합니다.'))
        self.assertTrue(accepted(report))

    def test_numbers_outside_the_script_are_errors(self):
        for bad in (4, -1, '2', 2.0, True, None):
            self.assertTrue(audit(numbered(explanation=bad), TEXT, SOURCE), bad)

    def test_zero_means_the_element_is_missing_and_holds_the_script(self):
        report = numbered(payoff=0)
        self.assertEqual(audit(report, TEXT, SOURCE), [])          # an honest answer, not a parser failure
        self.assertFalse(accepted(report))
        report = numbered(question=2, explanation=2)               # one sentence cannot be both question and explanation
        self.assertEqual(audit(report, TEXT, SOURCE), [])
        self.assertFalse(accepted(report))
        report = numbered(non_repetitive=False)
        audit(report, TEXT, SOURCE)
        self.assertFalse(accepted(report))

    def test_source_support_is_found_when_the_reviewer_gives_none_or_a_non_literal_one(self):
        for given in ('', '원문에 없는 문장을 지어낸 인용입니다'):
            report = numbered(source_quote=given)
            self.assertEqual(audit(report, TEXT, SOURCE), [])
            self.assertIn(report['editorial']['source_quote'], SOURCE)
            self.assertTrue(report['editorial']['source_quote_found_by_audit'])
            self.assertTrue(accepted(report))
        literal = numbered(source_quote='대상 여부를 확인해야 한다')
        self.assertEqual(audit(literal, TEXT, SOURCE), [])
        self.assertEqual(literal['editorial']['source_quote'], '대상 여부를 확인해야 한다')
        self.assertNotIn('source_quote_found_by_audit', literal['editorial'])

    def test_an_explanation_that_shares_nothing_with_the_article_is_held(self):
        text = '왜 조건이 다른가요? 쉽게 말하면 고양이가 담장 위를 걷습니다. 그래서 우산을 챙겨야 합니다.'
        report = numbered()
        self.assertEqual(audit(report, text, SOURCE), [])
        self.assertEqual(report['editorial']['source_quote'], '')
        self.assertFalse(accepted(report))

    def test_review_shows_numbered_sentences_and_one_call_is_enough(self):
        writer = Mock()
        writer.json.return_value = numbered()
        result = review(writer, TEXT, SOURCE)
        self.assertEqual(writer.json.call_count, 1)
        self.assertTrue(accepted(result))
        prompt = writer.json.call_args.args[0]
        self.assertIn('[S1] 왜 조건이 다른가요? [S2] 쉽게 말하면 적용 범위가 다릅니다. [S3] 그래서 대상부터 확인해야 합니다.', prompt)
        self.assertIn('원문(검증 자료):', prompt)
        self.assertIn('대본(검수 대상):', prompt)
        self.assertIn('question_sentence', prompt)

    def test_labels_copied_into_a_finding_are_not_part_of_the_quote(self):
        report = numbered()
        report.update(score=70, facts_ok=False, issues=['x'], findings=[dict(
            script_quote='[S2] 쉽게 말하면 적용 범위가 다릅니다.', source_quote='적용 범위가 다르므로', reason='차이')])
        writer = Mock()
        writer.json.return_value = report
        result = review(writer, TEXT, SOURCE)
        self.assertEqual(writer.json.call_count, 1)
        self.assertEqual(result['findings'][0]['script_quote'], '쉽게 말하면 적용 범위가 다릅니다.')
        self.assertFalse(accepted(result))

    def test_the_title_review_does_not_get_sentence_labels(self):
        writer = Mock()
        value = passing()
        value.pop('editorial')
        writer.json.return_value = value
        review(writer, '제목입니다.', SOURCE, kind='title')
        self.assertNotIn('[S1]', writer.json.call_args.args[0])

    def test_reviewer_is_told_which_sentences_end_in_a_question_mark(self):
        self.assertEqual(asking('[훅]\n왜 다른가요? 같습니다. 정말입니까?” 끝입니다.'), [1])
        self.assertEqual(asking('그가 물었습니다. “왜 다른가요?”'), [2])          # a closing quote does not hide the question
        self.assertEqual(asking('물음이 없습니다. 그렇습니다.'), [])
        writer = Mock()
        writer.json.return_value = numbered()
        review(writer, TEXT, SOURCE)
        self.assertIn('물음표로 끝나는 대본 문장 = S1.', writer.json.call_args.args[0])
        writer.json.return_value = numbered(question=0)
        review(writer, '물음이 없습니다. 쉽게 말하면 다릅니다. 그래서 확인합니다.', SOURCE)
        self.assertIn('물음표로 끝나는 대본 문장 = 없음.', writer.json.call_args.args[0])
        value = passing()
        value.pop('editorial')
        writer.json.return_value = value
        review(writer, '제목입니까?', SOURCE, kind='title')
        self.assertNotIn('물음표로 끝나는', writer.json.call_args.args[0])

    def test_framing_review_sees_the_issue_drafts_that_passed_the_full_source_check(self):
        writer = Mock()
        def ask(prompt, limit):
            n = int(re.search(r'본문만 공백 기준 (\d+)어절', prompt)[1])
            return ' '.join(['설명합니다.'] * n)
        writer.ask.side_effect = ask
        seen = []
        def fake_review(w, text, sources, kind='script', source_bundle=None):
            seen.append((kind, sources))
            return passing()
        with tempfile.TemporaryDirectory() as tmp, patch('longform_system.daily.validate'), \
                patch('longform_system.daily.review', side_effect=fake_review):
            generate(writer, stories(), Path(tmp) / 'script.md')
        kinds = [kind for kind, _ in seen]
        self.assertEqual(kinds, ['script', 'script', 'script', 'framing'])
        framing = seen[-1][1]
        self.assertIn('전체 원문 검수를 통과한 이슈 대본', framing)
        for n in (1, 2, 3):
            self.assertIn(f'[이슈 {n}] 설명합니다.', framing)
        self.assertNotIn('전체 원문 검수를 통과한', seen[0][1])        # the issue reviews keep the plain article text


class NoInventedExplanations(unittest.TestCase):
    """2026-12-03..08: the contract asked for a '왜냐하면' sentence, and the model supplied causes, effects and
    predictions the article never stated; the factual review rejected every one of them."""

    def test_the_explanation_may_only_rest_on_what_the_source_says(self):
        for index in (2, 3, 4):
            text = direction(index)
            self.assertNotIn("'왜냐하면'", text)
            self.assertIn('원문이 밝힌 이유', text)
            self.assertIn('짐작해 쓰지', text)
            self.assertIn('전망·영향 단정 금지', text)
            self.assertIn('예고를 하지 마라', text)

    def test_every_section_is_told_not_to_add_interpretation(self):
        for index in range(7):
            text = direction(index)
            self.assertIn('해석을', text)
            self.assertIn('귀속', text)

    def test_the_implications_section_does_not_invent_a_next_step(self):
        text = direction(5)
        self.assertIn('원문이 아직 정해지지 않았다고 밝힌', text)
        self.assertIn('짐작해 보태지 마라', text)
