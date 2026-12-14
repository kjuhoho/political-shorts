"""2026-12-10 (owner): besides the 5-minute briefing, a video that sets the progressive-leaning and the conservative-leaning
coverage of an event the shorts ran side by side, so shorts viewers flow to it."""
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from . import daily
from .daily import viewpoint_stories, write_titles
from .editorial import direction, viewpoint_direction
from .guards import review, viewpoint_note
from .test_editorial import passing
from .test_relaxed import run
from .test_visuals import stories
from .title_ideas import title_request
from . import viewpoints as viewpoints_module
from .viewpoints import (LABEL, description_head, format_for, is_viewpoints, pick, plain_title, recent_shorts, related,
                         side, tokens)

KST = ZoneInfo('Asia/Seoul')
NOW = datetime(2026, 12, 10, 13, 0, tzinfo=KST)


def article(name, title, lean, body=None, weight=.7):
    return dict(name=name, title=title, lean=lean, url=f'https://example.org/{name}/{sum(map(ord, title)) % 9999}',
                published='2026-12-10T09:00:00+09:00', weight=weight, body=body or (title + ' 본문입니다. ') * 30)


EVENT = '조희대 대법원장 탄핵소추안 본회의 보고'
WIRE = article('연합뉴스 정치', EVENT, 'wire', weight=1.0)
LEFT = article('한겨레 정치', '조희대 탄핵소추안 보고, 사법부 책임 물을 때', 'left')
RIGHT = article('조선일보 정치', '조희대 탄핵소추안 강행, 사법부 흔들기 논란', 'right')
OTHER = article('연합뉴스 사회', '기준금리 동결 한국은행 금통위 결정', 'wire', weight=1.0)


class WhichOutletIsWhichSide(unittest.TestCase):
    def test_only_the_configured_leans_count(self):
        self.assertEqual([side(dict(lean=x)) for x in ('left', 'right', 'wire', 'center', None)],
                         ['left', 'right', 'wire', 'other', 'other'])

    def test_tokens_drop_filler_words(self):
        self.assertEqual(tokens('[사설] 대통령 정부 국회 조희대 탄핵'), {'조희대', '탄핵'})


class FindingTheSameEvent(unittest.TestCase):
    def test_two_shared_headline_words_are_one_event(self):
        names = [a['name'] for a in related(WIRE, [WIRE, LEFT, RIGHT, OTHER])]
        self.assertEqual(names, ['연합뉴스 정치', '한겨레 정치', '조선일보 정치'])

    def test_one_shared_word_needs_the_rest_of_the_headline_in_the_articles_opening(self):
        editorial = article('경향신문 정치', '조희대의 선택', 'left',
                            body='대법원장 탄핵소추안이 본회의에 보고됐다. ' + '내용입니다. ' * 40)
        self.assertIn(editorial, related(WIRE, [WIRE, editorial]))
        unrelated = article('경향신문 정치', '조희대 전 대법관의 강연', 'left', body='강연 소식입니다. ' * 40)
        self.assertNotIn(unrelated, related(WIRE, [WIRE, unrelated]))
        passing_mention = article('경향신문 정치', '조희대 전 대법관의 강연', 'left', body='강연에서 탄핵소추안 이야기는 나오지 않았다. ' * 5)
        self.assertNotIn(passing_mention, related(WIRE, [WIRE, passing_mention]))      # two words are not the whole headline

    def test_the_lead_is_always_first_and_never_repeated(self):
        found = related(WIRE, [WIRE, WIRE, LEFT])
        self.assertEqual(found[0], WIRE)
        self.assertEqual(sum(a is WIRE for a in found), 1)


class PickingTheEvent(unittest.TestCase):
    def test_an_event_with_wire_progressive_and_conservative_coverage_makes_three_stories(self):
        found = pick([WIRE, LEFT, RIGHT, OTHER])
        roles = [s['role'] for s in found['stories']]
        self.assertEqual(roles, ['facts', 'left', 'right'])
        self.assertEqual([side(s['sources'][0]) for s in found['stories']], ['wire', 'left', 'right'])
        self.assertTrue(all(s['format'] == 'viewpoints' and s['label'] == LABEL[s['role']] for s in found['stories']))
        self.assertEqual([s['headline'] for s in found['stories']], [WIRE['title'], LEFT['title'], RIGHT['title']])
        self.assertEqual(found['topic'], EVENT)
        self.assertTrue(is_viewpoints(found['stories']))

    def test_without_a_side_there_is_no_two_readings_video(self):
        self.assertIsNone(pick([WIRE, LEFT, OTHER]))                       # no conservative coverage
        self.assertIsNone(pick([WIRE, RIGHT, OTHER]))                      # no progressive coverage
        self.assertIsNone(pick([LEFT, RIGHT]))                             # no wire report to state the facts
        self.assertIsNone(pick([]))

    def test_an_outlet_is_one_voice_however_many_articles_it_ran(self):
        again = article('한겨레 정치', '조희대 탄핵소추안, 한겨레 두 번째 기사', 'left')
        found = pick([WIRE, LEFT, again, RIGHT])
        self.assertEqual([s['name'] for s in found['stories'][1]['sources']], ['한겨레 정치'])

    def test_each_side_keeps_at_most_two_outlets(self):
        more = [article(n, f'조희대 탄핵소추안 {n} 보도', 'left') for n in ('경향신문 정치', '오마이뉴스 정치')]
        found = pick([WIRE, LEFT, *more, RIGHT])
        self.assertEqual(len(found['stories'][1]['sources']), 2)

    def test_the_event_a_recent_short_covered_wins(self):
        other_wire = article('뉴시스 정치', '한준호 청문회 중수청 이해충돌 공정성 논란', 'wire', weight=.9)
        other_left = article('경향신문 정치', '한준호 청문회 공정성 이해충돌 쟁점', 'left')
        other_right = article('동아일보 정치', '한준호 청문회 이해충돌 공정성 공방', 'right')
        articles = [WIRE, LEFT, RIGHT, other_wire, other_left, other_right]
        shorts = [dict(video_id='abc123', headline='한준호, 중수청 수사 이해충돌 우려에 직무 회피')]
        found = pick(articles, shorts)
        self.assertIn('한준호', found['topic'])
        self.assertEqual(found['shorts'], shorts)
        self.assertEqual(pick(articles, [])['topic'], pick(articles)['topic'])          # without shorts: the same rule as before

    def test_matching_shorts_are_listed_at_most_three(self):
        shorts = [dict(video_id=f'v{i}', headline=f'조희대 탄핵소추안 쟁점 {i}') for i in range(5)]
        self.assertEqual(len(pick([WIRE, LEFT, RIGHT], shorts)['shorts']), 3)

    def test_a_short_that_shares_only_one_word_with_the_event_is_not_linked(self):
        shorts = [dict(video_id='x', headline='조희대 관련 없는 청문회 일정 안내')]
        self.assertEqual(pick([WIRE, LEFT, RIGHT], shorts)['shorts'], [])

    def test_a_short_about_something_else_is_not_linked(self):
        self.assertEqual(pick([WIRE, LEFT, RIGHT], [dict(video_id='x', headline='기준금리 동결 한국은행')])['shorts'], [])


class WhichDayWhichFormat(unittest.TestCase):
    def test_the_schedule_builds_the_briefing_every_day_until_the_format_is_switched_on(self):
        self.assertIs(viewpoints_module.SCHEDULED, False)
        self.assertEqual([format_for(date(2026, 12, d)) for d in range(10, 17)], ['brief'] * 7)
        self.assertEqual(format_for(date(2026, 12, 13), 'auto'), 'brief')

    def test_once_switched_on_odd_days_are_two_readings_and_even_days_the_briefing(self):
        with patch.object(viewpoints_module, 'SCHEDULED', True):
            self.assertEqual(date(2026, 12, 10).toordinal() % 2, 0)
            self.assertEqual(format_for(date(2026, 12, 10)), 'brief')
            self.assertEqual(format_for(date(2026, 12, 11)), 'viewpoints')
            self.assertEqual([format_for(date(2026, 12, d)) for d in (12, 13, 14)], ['brief', 'viewpoints', 'brief'])

    def test_a_manual_run_can_name_the_format(self):
        self.assertEqual(format_for(date(2026, 12, 10), 'viewpoints'), 'viewpoints')
        self.assertEqual(format_for(date(2026, 12, 11), ' Brief '), 'brief')
        self.assertEqual(format_for(date(2026, 12, 11), 'viewpoints'), 'viewpoints')       # a manual run can always ask
        self.assertEqual(format_for(date(2026, 12, 10), ''), 'brief')


class ShortsOfTheLastDays(unittest.TestCase):
    def history(self, rows):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'topic_history.json'
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
        return path

    def test_recent_youtube_shorts_newest_first_once_per_headline(self):
        ts = int(NOW.timestamp())
        path = self.history([
            dict(published_ts=ts - 3600, headline='오래된 아님', remote_id='v1', platform='youtube'),
            dict(published_ts=ts - 60, headline='두 번째 주제', remote_id='v2', platform='youtube'),
            dict(published_ts=ts - 60, headline='두 번째 주제', remote_id='v2', platform='youtube'),
            dict(published_ts=ts - 60, headline='같은 영상 다른 주제', remote_id='v2', platform='youtube'),
            dict(published_ts=ts - 9 * 24 * 3600, headline='낡은 주제', remote_id='v0', platform='youtube'),
            dict(published_ts=ts - 60, headline='인스타', remote_id='i1', platform='instagram'),
            dict(published_ts=ts - 60, headline='영상 없음', remote_id='', platform='youtube'),
        ])
        self.assertEqual([(r['video_id'], r['headline']) for r in recent_shorts(path, NOW)],
                         [('v2', '두 번째 주제'), ('v2', '같은 영상 다른 주제'), ('v1', '오래된 아님')])

    def test_a_missing_or_broken_history_gives_nothing(self):
        self.assertEqual(recent_shorts(Path('/no/such/history.json'), NOW), [])
        broken = Path(tempfile.mkdtemp()) / 'h.json'
        broken.write_text('not json', encoding='utf-8')
        self.assertEqual(recent_shorts(broken, NOW), [])
        self.assertEqual(recent_shorts(self.history({'a': 1}), NOW), [])


class WhatTheTwoReadingsDescriptionSays(unittest.TestCase):
    def test_it_says_what_the_video_is_labels_the_sides_and_links_the_shorts(self):
        found = pick([WIRE, LEFT, RIGHT], [dict(video_id='abc123', headline='조희대 탄핵소추안 쟁점')])
        text = description_head(found['stories'], found['shorts'])
        self.assertIn('진보 성향 매체와 보수 성향 매체', text)
        self.assertIn('어느 쪽이 옳은지는 판단하지 않습니다', text)
        self.assertIn('대략적인 분류', text)
        self.assertIn('https://www.youtube.com/shorts/abc123', text)
        self.assertIn('진보 성향 매체 · 한겨레 정치', text)
        self.assertIn('보수 성향 매체 · 조선일보 정치', text)
        self.assertIn('확인된 사실 · 연합뉴스 정치', text)

    def test_the_labelled_sources_can_be_left_out_and_no_shorts_means_no_shorts_block(self):
        found = pick([WIRE, LEFT, RIGHT])
        text = description_head(found['stories'], found['shorts'], with_sources=False)
        self.assertNotIn('시각별 출처', text)
        self.assertNotIn('먼저 다룬 쇼츠', text)

    def test_the_plain_title_says_what_the_video_is(self):
        title = plain_title('조희대 대법원장 탄핵소추안 본회의 보고 안건 상정과 처리 일정 논의')
        self.assertIn('진보·보수 매체', title)
        self.assertLessEqual(len(title), 48)
        self.assertNotIn('5분 브리핑', title)


class WhatEachSectionIsToldToDo(unittest.TestCase):
    def test_the_three_issue_sections_have_three_different_jobs(self):
        texts = [viewpoint_direction(i) for i in (2, 3, 4)]
        self.assertEqual(len(set(texts)), 3)
        self.assertIn('확인된 사실', texts[0])
        self.assertIn('진보 성향', texts[1])
        self.assertNotIn('보수 성향으로 분류되는 매체는 이 사안을', texts[1])
        self.assertIn('보수 성향', texts[2])

    def test_every_section_forbids_generalising_a_whole_camp_and_judging_which_side_is_right(self):
        for index in range(7):
            text = viewpoint_direction(index)
            self.assertIn('한 진영 전체의 생각으로 일반화하지 마라', text, index)
            self.assertIn('판단은 시청자의 몫', text, index)

    def test_the_summary_and_the_implications_cover_both_sides(self):
        self.assertIn('갈리는 지점', viewpoint_direction(5))
        self.assertIn('하나씩 요약', viewpoint_direction(6))

    def test_the_briefing_directions_are_untouched(self):
        for index in range(7):
            self.assertEqual(direction(index), direction(index, 'brief'))
            self.assertNotEqual(direction(index), direction(index, 'viewpoints'))


class WhatTheReviewerIsToldAboutASide(unittest.TestCase):
    def test_a_side_section_is_not_marked_down_for_leaving_out_the_other_side_but_must_attribute(self):
        note = viewpoint_note('script', dict(role='left', label=LABEL['left']), '')
        self.assertIn('진보 성향 매체', note)
        self.assertIn('감점하지 마라', note)
        self.assertIn('일반화', note)
        self.assertIn('귀속', note)

    def test_the_facts_section_must_hold_only_confirmed_facts(self):
        self.assertIn('확인되는 사실만', viewpoint_note('script', dict(role='facts'), ''))

    def test_the_framing_review_checks_the_balance_between_the_two(self):
        self.assertIn('같은 비중', viewpoint_note('framing', None, 'viewpoints'))

    def test_the_briefing_gets_no_extra_note(self):
        self.assertEqual(viewpoint_note('script', dict(headline='x', sources=[]), ''), '')
        self.assertEqual(viewpoint_note('framing', None, ''), '')
        self.assertEqual(viewpoint_note('title', None, 'viewpoints'), '')

    def test_the_note_reaches_the_prompt_of_a_side_section_only(self):
        def prompt_for(bundle, **extra):
            writer = Mock()
            writer.json.return_value = passing()
            try:
                review(writer, '대본 문장입니다.', '원문 자료입니다.', source_bundle=bundle, **extra)
            except RuntimeError:
                pass                                                     # grounding of the fake answer is not the point
            return writer.json.call_args_list[0].args[0]

        self.assertIn('반대쪽 시각이 이 구간에 없는 것은', prompt_for(dict(role='right', label=LABEL['right'], sources=[])))
        self.assertNotIn('반대쪽 시각이 이 구간에 없는 것은', prompt_for(dict(headline='x', sources=[])))
        self.assertIn('같은 비중', prompt_for(None, kind='framing', mode='viewpoints'))


def viewpoint_story_list():
    return [dict(story, role=role, label=LABEL[role], format='viewpoints')
            for story, role in zip(stories(), ('facts', 'left', 'right'))]


class WritingTheTwoReadingsScript(unittest.TestCase):
    def test_the_section_prompts_describe_the_format_and_the_briefing_prompts_do_not(self):
        reviews = []

        def fake_review(w, text, sources, kind='script', source_bundle=None, mode=''):
            reviews.append((kind, (source_bundle or {}).get('role'), mode))
            return passing()

        _, _, writer, _ = run(False, fake_review, story_list=viewpoint_story_list())
        prompts = [call.args[0] for call in writer.ask.call_args_list]
        self.assertEqual(len(prompts), 7)
        self.assertTrue(all('진보 성향 매체의 시각→보수 성향 매체의 시각' in p for p in prompts))
        self.assertTrue(all('상대 입장을 확인하지 못했다고 밝혀라' not in p for p in prompts))
        self.assertTrue(any("진보 성향으로 분류되는 매체는 이 사안을 어떻게 다뤘을까요" in p for p in prompts))
        self.assertIn(('script', 'left', ''), reviews)
        self.assertIn(('script', 'right', ''), reviews)
        self.assertIn(('framing', None, 'viewpoints'), reviews)

        _, _, writer, _ = run(False, lambda w, text, sources, kind='script', source_bundle=None: passing())
        briefing = [call.args[0] for call in writer.ask.call_args_list]
        self.assertTrue(all('진보 성향 매체의 시각' not in p for p in briefing))
        self.assertTrue(all('상대 입장을 확인하지 못했다고 밝혀라' in p for p in briefing))

    def test_a_briefing_review_is_never_given_the_mode_argument(self):
        calls = []

        def plain_review(w, text, sources, kind='script', source_bundle=None):   # the briefing's old signature
            calls.append(kind)
            return passing()

        run(False, plain_review)
        self.assertIn('framing', calls)


class WhenTheTwoReadingsCannotBeBuilt(unittest.TestCase):
    def test_a_failure_or_a_missing_side_means_the_briefing_not_an_error(self):
        with patch('longform_system.daily.pick', side_effect=KeyError('published')):
            self.assertIsNone(viewpoint_stories([WIRE]))
        with patch('longform_system.daily.pick', return_value=None):
            self.assertIsNone(viewpoint_stories([WIRE]))

    def test_a_found_event_carries_its_topic_and_shorts_on_the_first_story(self):
        found = dict(stories=viewpoint_story_list(), topic='조희대 탄핵소추안', shorts=[dict(video_id='v', headline='h')])
        with patch('longform_system.daily.pick', return_value=found), patch('longform_system.daily.recent_shorts', return_value=[]):
            made = viewpoint_stories([WIRE])
        self.assertEqual(made[0]['topic'], '조희대 탄핵소추안')
        self.assertEqual(made[0]['linked_shorts'], [dict(video_id='v', headline='h')])


class TitlesOfTheTwoReadings(unittest.TestCase):
    def test_the_request_asks_for_the_contrast_frame_and_forbids_taking_a_side(self):
        plain = title_request(['가'], '원문', '질문형', [], '2026년 12월 11일')
        two = title_request(['가'], '원문', '대비형', [], '2026년 12월 11일', viewpoints=True)
        self.assertNotIn('진보 성향 매체와 보수 성향 매체', plain)
        self.assertIn('진보 성향 매체와 보수 성향 매체', two)
        self.assertIn('한쪽을 편드는 말은 쓰지 마라', two)

    def test_the_writer_is_asked_for_the_contrast_frame_and_draws_on_all_three_sources(self):
        writer = Mock()
        writer.json.return_value = {'titles': []}
        with patch('longform_system.daily.evidence', side_effect=lambda s, budget=0: f"근거:{s['role']}"), \
                patch('longform_system.daily.recent_titles', return_value=[]):
            result = write_titles(writer, viewpoint_story_list(), date(2026, 12, 11))
        prompt = writer.json.call_args.args[0]
        self.assertEqual(result['pattern'], '대비형')
        self.assertIn('오늘 가장 먼저 고려할 틀: 대비형', prompt)
        self.assertIn('진보 성향 매체와 보수 성향 매체가 어떻게 다르게 다뤘는지', prompt)          # the rule that forbids taking a side
        for role in ('facts', 'left', 'right'):
            self.assertIn(f'근거:{role}', prompt)


class ThePublishedReceiptRemembersTheFormat(unittest.TestCase):
    def test_the_receipt_records_the_format_and_the_topic_for_the_shorts_to_find(self):
        import inspect
        from . import youtube_upload
        source = inspect.getsource(youtube_upload.upload)
        self.assertIn("'format': meta.get('format', 'brief')", source)
        self.assertIn("'topic': meta.get('topic', '')", source)


if __name__ == '__main__':
    unittest.main()
