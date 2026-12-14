"""2026-12-13 (an odd day) went without a longform. The two-readings draft was rejected for a missing briefing date, both
retries resumed that dead draft, and the draft itself called a wire agency progressive-leaning. Behind it, the format
almost never found its three sides because research.collect() keeps only the 54 heaviest rows and the wire agencies
outweigh the outlets that carry the two readings. These tests pin each of those."""
import json
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from . import daily
from . import viewpoints as viewpoints_module
from .daily import briefing_date, two_readings_allowed
from .test_relaxed import run
from .test_viewpoints import viewpoint_story_list
from .viewpoints import (event_candidates, find_event, gather, lean_note, mislabeled_outlets, outlet_leans, side, tokens)
from .viewpoints import MAX_LEAD_WORDS

KST = ZoneInfo('Asia/Seoul')
DATE = '2026년 12월 13일'
DRAFT = Path(__file__).parent / 'fixtures' / 'viewpoints-draft-2026-12-13.md'


def row(name, title, lean, url=None, weight=.7, body=''):
    return dict(name=name, title=title, lean=lean, url=url or f'https://example.org/{name}/{sum(map(ord, title))}',
                published='2026-12-14T09:00:00+09:00', weight=weight, body=body)


def real_stories():
    """The three stories of the failed 12-13 draft: the outlets and the lean the channel gave them (no article text)."""
    return [dict(headline=h, role=role, sources=[row(name, h, lean)])
            for h, role, name, lean in (('대구과학고 총학생회, 고교단위 첫 대법원장 탄핵 관련 시국선언', 'facts', '연합뉴스 정치', 'wire'),
                                        ('민주당, 대학가 조희대 탄핵 반대 시국선언에 “취지 부합 안 해”', 'left', '경향신문 정치', 'left'),
                                        ('“안 올렸다” 밝힌 고교 학생회, 시국선언문 삭제 안 했다', 'right', '국민일보 정치', 'right'))]


class TheBriefingDateIsAlwaysInTheHook(unittest.TestCase):
    def hook(self):
        return re.split(r'(?m)^## .*$', DRAFT.read_text(encoding='utf-8'))[1].strip()

    def test_the_example_date_the_real_12_13_hook_copied_is_replaced_by_the_briefing_date(self):
        hook = self.hook()
        plain = hook.replace(' ', ' ')                                      # the writer used narrow no-break spaces
        self.assertIn('2026년 12월 01일 브리핑입니다', plain)                    # what the writer copied from the prompt's example
        fixed = briefing_date(hook, DATE)
        self.assertIn('오늘은 2026년 12월 13일 브리핑입니다.', fixed)
        self.assertNotIn('12월 01일', fixed)
        self.assertEqual(fixed.replace(DATE, '2026년 12월 01일'), plain)        # nothing else about the hook changed

    def test_a_missing_date_becomes_a_sentence_after_the_first_one(self):
        self.assertEqual(briefing_date('가장 큰 쟁점은 무엇일까요? 이어서 설명합니다.', DATE),
                         f'가장 큰 쟁점은 무엇일까요? 오늘은 {DATE} 브리핑입니다. 이어서 설명합니다.')
        self.assertEqual(briefing_date('물음 없이 끝나는 훅', DATE), f'물음 없이 끝나는 훅 오늘은 {DATE} 브리핑입니다.')

    def test_a_hook_that_already_states_the_date_is_left_alone(self):
        for hook in (f'무엇일까요? 오늘은 {DATE} 브리핑입니다.', '무엇일까요? 2026년 12월 13일 기준입니다.', '무엇일까요? 2026년 12월 13일 브리핑입니다.'):
            self.assertEqual(briefing_date(hook, DATE), hook)
            self.assertEqual(briefing_date(briefing_date(hook, DATE), DATE), hook)

    def test_another_day_in_the_same_month_is_not_the_briefing_date(self):
        fixed = briefing_date('무엇일까요? 2026년 12월 3일 사건입니다.', DATE)           # the 3rd is not the 13th
        self.assertIn(f'오늘은 {DATE} 브리핑입니다.', fixed)
        self.assertIn('2026년 12월 3일 사건입니다.', fixed)

    def test_insert_false_corrects_a_wrong_date_but_adds_no_sentence(self):
        self.assertEqual(briefing_date('물음? 오늘은 2026년 12월 01일 브리핑입니다.', DATE, insert=False), f'물음? 오늘은 {DATE} 브리핑입니다.')
        self.assertEqual(briefing_date('물음? 날짜가 없습니다.', DATE, insert=False), '물음? 날짜가 없습니다.')

    def test_every_script_validated_states_the_date_even_when_the_writer_never_did(self):
        _, _, _, checker = run(False, lambda *a, **k: __import__('longform_system.test_editorial', fromlist=['passing']).passing())
        today = datetime.now(KST)
        pattern = re.compile(fr'{today.year}년\s*0?{today.month}월\s*0?{today.day}일')
        self.assertTrue(checker.call_args_list)
        self.assertTrue(all(pattern.search(call.args[0]) for call in checker.call_args_list))

    def test_a_copied_example_date_is_corrected_before_the_reviewers_read_the_hook(self):
        passing = __import__('longform_system.test_editorial', fromlist=['passing']).passing
        seen = []

        def review(w, text, sources, kind='script', source_bundle=None, mode=''):
            seen.append((kind, text))
            return passing()

        today = datetime.now(KST)
        example = f'{today.year}년 {2 if (today.month, today.day) == (1, 1) else 1:02d}월 01일'       # the right year, another day
        script, _, _, _ = run(False, review, hook_head=f'오늘은 {example} 브리핑입니다.')
        framing = [text for kind, text in seen if kind == 'framing'][0]
        self.assertNotIn(example, framing)
        self.assertIn(f'{today.year}년 {today.month:02d}월 {today.day:02d}일 브리핑입니다', framing)
        self.assertNotIn(example, script)

    def test_the_sentence_is_added_after_review_so_the_reviewers_numbering_is_untouched(self):
        seen = []

        def review(w, text, sources, kind='script', source_bundle=None, mode=''):
            seen.append(text)
            return __import__('longform_system.test_editorial', fromlist=['passing']).passing()

        run(False, review)
        self.assertTrue(seen and all('브리핑입니다' not in text for text in seen))


class AnOutletIsNeverOnTheWrongSide(unittest.TestCase):
    def test_the_real_12_13_draft_called_the_wire_agency_progressive(self):
        with self.assertRaisesRegex(RuntimeError, '연합뉴스 is not a 진보'):
            mislabeled_outlets(DRAFT.read_text(encoding='utf-8'), real_stories())

    def test_right_labels_pass_and_wrong_ones_raise_in_either_word_order(self):
        stories = real_stories()
        for fine in ('진보 성향 매체인 경향신문은 이렇게 전했습니다.', '보수 성향으로 분류되는 국민일보는 12일 보도에서', '경향신문은 진보 성향 매체입니다.',
                     '진보 성향으로 분류되는 매체는 이 사안을 어떻게 다뤘을까요?', '연합뉴스는 통신사입니다.', '진보 성향의 한겨레는 달리 봤습니다.'):
            mislabeled_outlets(fine, stories)                                   # an outlet that is not in these stories is no concern of the check
        for wrong in ('보수 성향 매체인 경향신문은 이렇게 전했습니다.', '진보 성향으로 분류되는 국민일보는 12일 보도에서', '국민일보는 진보 성향 매체입니다.',
                      '연합뉴스는 보수 성향 매체입니다.', '진보 성향 매체인 연합뉴스'):
            with self.assertRaises(RuntimeError, msg=wrong):
                mislabeled_outlets(wrong, stories)

    def test_the_prompt_names_which_outlet_is_which(self):
        note = lean_note(real_stories())
        self.assertIn('진보 성향 = 경향신문', note)
        self.assertIn('보수 성향 = 국민일보', note)
        self.assertIn('통신·방송 = 연합뉴스', note)
        self.assertEqual(outlet_leans(real_stories()), {'연합뉴스': 'wire', '경향신문': 'left', '국민일보': 'right'})

    def test_the_writer_is_told_and_the_narration_is_checked_only_in_the_two_readings_format(self):
        passing = __import__('longform_system.test_editorial', fromlist=['passing']).passing
        _, _, writer, _ = run(False, lambda *a, **k: passing(), story_list=viewpoint_story_list())
        prompts = [call.args[0] for call in writer.ask.call_args_list]
        self.assertTrue(all('매체 분류(채널이 정한 대략적인 구분)' in p and '통신·방송 매체에는 진보나 보수라는 말을 붙이지 마라' in p for p in prompts))
        _, _, writer, _ = run(False, lambda *a, **k: passing())
        self.assertTrue(all('매체 분류' not in call.args[0] for call in writer.ask.call_args_list))      # the briefing's prompts are unchanged


class TheLabelCheckRunsWhileTheScriptIsWritten(unittest.TestCase):
    def named(self):
        stories = viewpoint_story_list()
        for story, (name, lean) in zip(stories, (('연합뉴스 정치', 'wire'), ('한겨레 정치', 'left'), ('조선일보 정치', 'right'))):
            for source in story['sources']:
                source.update(name=name, lean=lean)
        return stories

    def prompts(self, writer):
        return [call.args[0] for call in writer.ask.call_args_list]

    def test_a_wire_agency_called_progressive_is_sent_back_for_one_repair(self):
        passing = __import__('longform_system.test_editorial', fromlist=['passing']).passing
        _, _, writer, _ = run(False, lambda *a, **k: passing(), story_list=self.named(),
                              hook_head='진보 성향 매체인 연합뉴스는 이렇게 전했습니다.')
        repairs = [p for p in self.prompts(writer) if '기계 검사 오류' in p]
        self.assertEqual(len(repairs), 1)
        self.assertIn('Outlet on the wrong side: 연합뉴스', repairs[0])

    def test_a_correctly_labelled_hook_needs_no_repair(self):
        passing = __import__('longform_system.test_editorial', fromlist=['passing']).passing
        _, _, writer, _ = run(False, lambda *a, **k: passing(), story_list=self.named(),
                              hook_head='진보 성향 매체인 한겨레는 이렇게 전했습니다.')
        self.assertFalse([p for p in self.prompts(writer) if '기계 검사 오류' in p])

    def test_the_briefing_has_no_such_check(self):
        passing = __import__('longform_system.test_editorial', fromlist=['passing']).passing
        _, _, writer, _ = run(False, lambda *a, **k: passing(), hook_head='진보 성향 매체인 연합뉴스는 이렇게 전했습니다.')
        self.assertFalse([p for p in self.prompts(writer) if '기계 검사 오류' in p])


HEADLINES = json.loads((Path(__file__).parent / 'fixtures' / 'headlines-2026-12-14.json').read_text(encoding='utf-8'))


def headline(*words):
    """The one real headline of 2026-12-14 that contains all of `words`."""
    found = [r for r in HEADLINES if all(w in r['title'] for w in words)]
    assert len(found) == 1, (words, [r['title'] for r in found])
    return found[0]


def leads(events):
    return [event['lead']['title'] for event in events]


class FindingEventsInTheHeadlines(unittest.TestCase):
    """The 263 headlines the feeds carried on 2026-12-14, when one story (조희대 탄핵, 한준호) filled a quarter of them."""

    def test_a_wire_headline_of_a_dozen_words_is_a_roundup_not_a_lead(self):
        hub = headline('[정치쇼] 박지원')
        self.assertGreater(len(tokens(hub['title'])), MAX_LEAD_WORDS)
        for event in event_candidates(HEADLINES, limit=50):
            self.assertLessEqual(len(tokens(event['lead']['title'])), MAX_LEAD_WORDS)

    def test_the_real_events_all_three_sides_covered_are_found(self):
        titles = ' | '.join(leads(event_candidates(HEADLINES, limit=12)))
        for phrase in ('한준호 임명 강행 기류', '한국 주식시장 저평가', '유승민 딸, 교수임용', '마이애미 도착', '강유정 문체부 장관 후보자',
                       '지지율 33.2%', '구미 3개 대학'):
            self.assertIn(phrase, titles)

    def test_an_interview_that_touches_five_topics_is_not_an_event(self):
        """The 12-14 finder paired a talk-show headline with a poll and a Blue House reaction: three different events."""
        hub = headline('[정치쇼] 박지원')
        self.assertNotIn(hub['title'], leads(event_candidates(HEADLINES, limit=50)))

    def test_two_different_hearings_that_share_only_the_words_adopt_and_walk_out_are_not_one_event(self):
        """'청문보고서 채택…국힘 퇴장' is the headline of two ministers' hearings; the hot-topic words do not make one event."""
        lead = headline('한준호 행안장관 후보 인사청문보고서 與주도 채택…국힘 퇴장(종합)')
        self.assertNotIn(lead['title'], leads(event_candidates(HEADLINES, limit=50)))

    def test_every_event_pairs_headlines_that_share_rare_words_with_the_lead(self):
        for event in event_candidates(HEADLINES, limit=12):
            self.assertGreaterEqual(event['nearest'], 9.0)
            for kind in ('left', 'right'):
                shared = tokens(event['lead']['title']) & tokens(event['by_side'][kind][0]['title'])
                self.assertGreaterEqual(len(shared), 2, (event['lead']['title'], event['by_side'][kind][0]['title']))

    def test_the_event_a_recent_short_covered_comes_first_then_the_most_coherent(self):
        self.assertIn('한국 주식시장 저평가', event_candidates(HEADLINES)[0]['lead']['title'])        # no short: the most coherent event
        shorts = [dict(video_id='v1', headline='이 대통령 지지율 33.2% 취임 후 최저 기록')]
        first = event_candidates(HEADLINES, shorts)[0]
        self.assertIn('지지율 33.2%', first['lead']['title'])
        self.assertEqual(first['linked'], shorts)
        self.assertEqual(event_candidates(HEADLINES)[0]['linked'], [])
        by_coherence = [e['nearest'] for e in event_candidates(HEADLINES, limit=12) if not e['linked']]
        self.assertEqual(by_coherence, sorted(by_coherence, reverse=True))

    def test_a_short_about_something_else_is_not_linked(self):
        shorts = [dict(video_id='v2', headline='서영교 방중 취소 논란 확산')]
        self.assertTrue(all(not event['linked'] for event in event_candidates(HEADLINES, shorts, limit=12)))

    def test_each_side_lists_its_closest_headline_first_and_never_the_lead_itself(self):
        event = [e for e in event_candidates(HEADLINES, limit=12) if '유승민' in e['lead']['title']][0]
        self.assertIn('국민일보', event['by_side']['right'][0]['name'])
        self.assertNotIn(event['lead']['url'], [a['url'] for a in event['by_side']['wire']])

    def test_several_wire_headlines_of_one_event_make_one_candidate(self):
        found = leads(event_candidates(HEADLINES, limit=50))
        self.assertEqual(sum('강유정' in title for title in found), 1)

    def test_a_crowd_of_unrelated_wire_headlines_changes_nothing(self):
        crowd = [row('연합뉴스 정치', f'전혀 다른 기사 {n}번째 주제 {n * 7} 이야기', 'wire', weight=1.0) for n in range(60)]
        self.assertEqual(sorted(leads(event_candidates(HEADLINES + crowd, limit=12))), sorted(leads(event_candidates(HEADLINES, limit=12))))

    def test_an_event_without_a_progressive_or_without_a_conservative_outlet_is_not_a_candidate(self):
        wire = row('연합뉴스 정치', '감사원 유승민 딸 교수 임용 부정청탁 결론', 'wire', weight=1.0)
        right = row('조선일보 정치', '감사원 유승민 딸 교수 채용 공정성 훼손', 'right')
        left = row('경향신문 정치', '유승민 딸 교수 임용 감사원 결과에 정치보복 반발', 'left')
        self.assertEqual(event_candidates([wire, right]), [])
        self.assertEqual(event_candidates([wire, left]), [])
        self.assertEqual(len(event_candidates([wire, left, right])), 1)

    def test_the_limit_caps_the_candidates(self):
        self.assertEqual(len(event_candidates(HEADLINES, limit=2)), 2)


class FetchingOnlyTheChosenEvent(unittest.TestCase):
    def candidates(self):
        return event_candidates(HEADLINES, limit=3)

    def test_the_first_event_whose_three_sides_all_have_text_is_returned_with_the_text(self):
        candidates = self.candidates()
        event, got = gather(candidates, lambda url: 'text of ' + url)
        self.assertEqual(event['lead']['url'], candidates[0]['lead']['url'])
        self.assertEqual({side(a) for a in got}, {'wire', 'left', 'right'})
        self.assertTrue(all(a['body'] == 'text of ' + a['url'] for a in got))
        self.assertLessEqual(sum(side(a) == 'left' for a in got), 2)
        for kind in ('left', 'right'):
            names = [a['name'] for a in got if side(a) == kind]
            self.assertEqual(len(names), len(set(names)))                           # distinct outlets

    def test_an_unreadable_page_is_skipped_and_the_next_headline_of_that_side_is_used(self):
        event = self.candidates()[0]
        first_right = event['by_side']['right'][0]['url']
        _, got = gather([event], lambda url: '' if url == first_right else 'text')
        urls = {a['url'] for a in got}
        self.assertNotIn(first_right, urls)
        self.assertEqual({side(a) for a in got}, {'wire', 'left', 'right'})

    def test_when_the_lead_cannot_be_read_another_wire_report_of_the_event_stands_in(self):
        event = [e for e in event_candidates(HEADLINES, limit=12) if len(e['by_side']['wire']) >= 1][0]
        lead_url = event['lead']['url']
        _, got = gather([event], lambda url: '' if url == lead_url else 'text')
        self.assertNotIn(lead_url, {a['url'] for a in got})
        self.assertTrue(any(side(a) == 'wire' for a in got))

    def test_an_event_with_a_side_that_never_yields_text_gives_way_to_the_next_event(self):
        first, second = self.candidates()[:2]
        blind = {a['url'] for a in first['by_side']['right']}
        chosen, got = gather([first, second], lambda url: '' if url in blind else 'text')
        self.assertIs(chosen, second)
        self.assertTrue(got)

    def test_nothing_is_returned_when_no_event_can_be_read(self):
        self.assertEqual(gather(self.candidates(), lambda url: ''), (None, []))
        self.assertEqual(gather([], lambda url: 'text'), (None, []))

    def test_two_headlines_of_one_outlet_are_one_voice(self):
        event = self.candidates()[0]
        twin = dict(event['by_side']['right'][0], url='https://example.org/twin', title=event['by_side']['right'][0]['title'] + ' 속보')
        event = dict(event, by_side=dict(event['by_side'], right=[event['by_side']['right'][0], twin] + event['by_side']['right'][1:]))
        _, got = gather([event], lambda url: 'text')
        names = [a['name'] for a in got if side(a) == 'right']
        self.assertEqual(len(names), len(set(names)))

    def test_at_most_two_outlets_speak_for_each_side(self):
        event = self.candidates()[0]
        many = [dict(event['by_side']['left'][0], name=f'매체{n}', url=f'https://example.org/m{n}') for n in range(5)]
        event = dict(event, by_side=dict(event['by_side'], left=many))
        _, got = gather([event], lambda url: 'text')
        self.assertEqual(sum(side(a) == 'left' for a in got), 2)

    def test_only_a_handful_of_pages_are_fetched_per_side(self):
        event = self.candidates()[0]
        many = [dict(event['by_side']['left'][0], name=f'매체{n}', url=f'https://example.org/m{n}') for n in range(12)]
        event = dict(event, by_side=dict(event['by_side'], left=many))
        calls = []
        gather([event], lambda url: calls.append(url) or '')
        self.assertLessEqual(len(calls), 1 + 4 + 4)

    def test_find_event_returns_the_three_stories_with_their_roles_and_the_text(self):
        shorts = [dict(video_id='v1', headline='이 대통령 지지율 33.2% 취임 후 최저 기록')]
        found = find_event(shorts, HEADLINES, lambda url: '본문입니다. ' * 80)
        self.assertEqual([s['role'] for s in found['stories']], ['facts', 'left', 'right'])
        self.assertIn('지지율 33.2%', found['topic'])
        self.assertEqual(found['shorts'], shorts)
        self.assertTrue(all(src['body'] for story in found['stories'] for src in story['sources']))
        self.assertEqual(found['stories'][0]['sources'][0]['title'], found['topic'])
        self.assertIsNone(find_event([], HEADLINES, lambda url: ''))
        self.assertIsNone(find_event([], [r for r in HEADLINES if side(r) != 'right'], lambda url: 'text'))


class TheLiveFinderFeedsTheTwoReadings(unittest.TestCase):
    """daily.viewpoint_stories() with the feeds and the pages replaced by the 12-14 headlines."""
    SHORTS = [dict(video_id='v1', headline='이 대통령 지지율 33.2% 취임 후 최저 기록')]

    def live(self, rows=None, text=lambda url: '본문입니다. ' * 80, shorts=None):
        with patch('longform_system.daily.headline_rows', return_value=HEADLINES if rows is None else rows) as feeds, \
                patch('longform_system.daily.article_text', side_effect=text) as pages, \
                patch('longform_system.daily.recent_shorts', return_value=self.SHORTS if shorts is None else shorts):
            return daily.viewpoint_stories(), feeds, pages

    def test_without_articles_the_day_s_headlines_are_read_and_only_the_chosen_event_s_pages_fetched(self):
        stories, feeds, pages = self.live()
        feeds.assert_called_once_with()
        self.assertEqual([s['role'] for s in stories], ['facts', 'left', 'right'])
        self.assertIn('지지율 33.2%', stories[0]['topic'])
        self.assertEqual(stories[0]['linked_shorts'], self.SHORTS)
        self.assertLessEqual(pages.call_count, 1 + 4 + 4)                     # not the 263 pages of the day

    def test_articles_a_caller_already_holds_are_used_and_the_feeds_are_not_read(self):
        with patch('longform_system.daily.headline_rows') as feeds, patch('longform_system.daily.recent_shorts', return_value=[]):
            self.assertIsNone(daily.viewpoint_stories([]))
        feeds.assert_not_called()

    def test_no_event_with_all_three_sides_means_the_briefing(self):
        stories, _, _ = self.live(rows=[r for r in HEADLINES if side(r) != 'right'])
        self.assertIsNone(stories)

    def test_pages_that_cannot_be_read_mean_the_briefing(self):
        stories, _, pages = self.live(text=lambda url: '')
        self.assertIsNone(stories)
        self.assertTrue(pages.called)

    def test_a_failing_feed_never_costs_the_day_its_video(self):
        with patch('longform_system.daily.headline_rows', side_effect=OSError('network is down')), \
                patch('longform_system.daily.recent_shorts', return_value=[]):
            self.assertIsNone(daily.viewpoint_stories())


class WhoMayBuildTheTwoReadings(unittest.TestCase):
    def test_a_manual_run_or_the_first_scheduled_attempt_at_the_normal_bar_may(self):
        self.assertTrue(two_readings_allowed('', '2026-12-15', False))
        self.assertTrue(two_readings_allowed('generation-2026-12-15', '2026-12-15', False))

    def test_a_retry_or_a_last_chance_attempt_never_may(self):
        self.assertFalse(two_readings_allowed('retry-2026-12-15', '2026-12-15', True))
        self.assertFalse(two_readings_allowed('retry2-2026-12-15', '2026-12-15', True))
        self.assertFalse(two_readings_allowed('retry-2026-12-15', '2026-12-15', False))          # whatever the bar says
        self.assertFalse(two_readings_allowed('generation-2026-12-15', '2026-12-15', True))     # started late in the evening
        self.assertFalse(two_readings_allowed('', '2026-12-15', True))                          # a manual run that asked for the last-chance bar
        self.assertFalse(two_readings_allowed('generation-2026-12-14', '2026-12-15', False))


class Stopped(Exception):
    pass


class WhichFormatEachAttemptBuilds(unittest.TestCase):
    """daily.main() with the network, the ledger and the model replaced: which stories reach the writer."""
    DAY = datetime(2026, 12, 15, 4, 0, tzinfo=KST)                  # an odd day

    def main_with(self, key_rows=(), event='schedule', env=None, resume=None, scheduled=True, hour=4):
        out = Path(tempfile.mkdtemp())
        made = dict(viewpoint=0, collect=0, stories=None, existing_passed=None)
        brief = [dict(headline='브리핑 이슈', sources=[row('연합뉴스 정치', '브리핑 이슈', 'wire')])]
        ledger = Mock()
        ledger.get.side_effect = lambda key: key in key_rows or None

        def viewpoints():
            made['viewpoint'] += 1
            return viewpoint_story_list()

        def collect():
            made['collect'] += 1
            return ['article']

        def writer(directory):
            made['stories'] = json.loads((directory / 'sources.json').read_text(encoding='utf-8'))
            raise Stopped

        env = {'GITHUB_EVENT_NAME': event, 'LONGFORM_FORMAT': '', 'LONGFORM_RELAXED': '', **(env or {})}        # whatever the runner sets
        argv = ['daily', '--output-dir', str(out)] + (['--resume-dir', str(resume)] if resume else [])
        with patch.dict('os.environ', env, clear=False), patch('sys.argv', argv), \
                patch.object(viewpoints_module, 'SCHEDULED', scheduled), \
                patch('longform_system.fish_audio.validate_config'), \
                patch('longform_system.daily.now', return_value=self.DAY.replace(hour=hour)), \
                patch('longform_system.ledger.Ledger', return_value=ledger), \
                patch('longform_system.daily.viewpoint_stories', side_effect=viewpoints), \
                patch('longform_system.daily.collect', side_effect=collect), \
                patch('longform_system.daily.select', return_value=brief), \
                patch('longform_system.international.enrich', side_effect=lambda stories, *a, **k: stories), \
                patch('longform_system.daily.Writer', side_effect=writer):
            with self.assertRaises(Stopped):
                daily.main()
        return made, ledger

    def draft_dir(self, stories):
        directory = Path(tempfile.mkdtemp())
        (directory / 'sources.json').write_text(json.dumps(stories, ensure_ascii=False), encoding='utf-8')
        (directory / '2026-12-15.script.md').write_text('## 0:00–0:20 | 훅\n초안입니다.', encoding='utf-8')
        return directory

    def test_the_first_scheduled_attempt_of_an_odd_day_builds_the_two_readings(self):
        made, ledger = self.main_with()
        self.assertEqual((made['viewpoint'], made['collect']), (1, 0))
        self.assertEqual(made['stories'][0]['role'], 'facts')
        ledger.reserve.assert_called_once()
        self.assertEqual(ledger.reserve.call_args.args[0], 'generation-2026-12-15')

    def test_a_retry_builds_the_briefing_and_never_looks_for_an_event(self):
        for rows in (('generation-2026-12-15',), ('generation-2026-12-15', 'retry-2026-12-15')):
            made, ledger = self.main_with(key_rows=rows)
            self.assertEqual((made['viewpoint'], made['collect']), (0, 1), rows)
            self.assertNotEqual(made['stories'][0].get('role'), 'facts')
            self.assertEqual(ledger.reserve.call_args.args[0], 'retry-2026-12-15' if len(rows) == 1 else 'retry2-2026-12-15')

    def test_the_first_attempt_started_late_in_the_evening_builds_the_briefing(self):
        made, _ = self.main_with(hour=21)
        self.assertEqual((made['viewpoint'], made['collect']), (0, 1))

    def test_until_the_format_is_switched_on_the_schedule_builds_the_briefing(self):
        made, _ = self.main_with(scheduled=False)
        self.assertEqual((made['viewpoint'], made['collect']), (0, 1))

    def test_a_manual_run_can_name_the_format_and_the_last_chance_bar_overrides_it(self):
        made, _ = self.main_with(event='workflow_dispatch', env={'LONGFORM_FORMAT': 'viewpoints'}, scheduled=False)
        self.assertEqual((made['viewpoint'], made['collect']), (1, 0))
        made, _ = self.main_with(event='workflow_dispatch', env={'LONGFORM_FORMAT': 'viewpoints', 'LONGFORM_RELAXED': 'true'}, scheduled=False)
        self.assertEqual((made['viewpoint'], made['collect']), (0, 1))

    def test_a_retry_does_not_resume_the_dead_two_readings_draft_of_the_failed_run(self):
        resume = self.draft_dir(viewpoint_story_list())
        made, _ = self.main_with(key_rows=('generation-2026-12-15',), resume=resume)
        self.assertEqual(made['collect'], 1)                                                    # a fresh briefing
        self.assertNotEqual(made['stories'][0].get('role'), 'facts')

    def test_a_retry_still_resumes_a_briefing_draft(self):
        resume = self.draft_dir([dict(headline='브리핑 이슈', sources=[row('연합뉴스 정치', '브리핑 이슈', 'wire')])])
        made, _ = self.main_with(key_rows=('generation-2026-12-15',), resume=resume)
        self.assertEqual((made['collect'], made['viewpoint']), (0, 0))
        self.assertEqual(made['stories'][0]['headline'], '브리핑 이슈')

    def test_a_manual_resume_of_a_two_readings_draft_keeps_it(self):
        resume = self.draft_dir(viewpoint_story_list())
        made, _ = self.main_with(event='workflow_dispatch', resume=resume, scheduled=False)
        self.assertEqual((made['collect'], made['viewpoint']), (0, 0))
        self.assertEqual(made['stories'][0]['role'], 'facts')


if __name__ == '__main__':
    unittest.main()
