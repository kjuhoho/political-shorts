import unittest
from unittest.mock import Mock

from longform_system.daily import attempt_key
from longform_system.gate import decide, kst_day

TODAY = '2026-12-03'


def run(run_id, conclusion, created='2026-12-03T06:25:00Z'):
    return {'databaseId': run_id, 'conclusion': conclusion, 'createdAt': created}


def gate(event='schedule', last='2026-12-02', rows=(), runs=(), artifacts=True):
    return decide(event, TODAY, last, lambda key: key in rows, list(runs), lambda run_id: artifacts)


class FirstAttempt(unittest.TestCase):
    def test_the_first_scheduled_slot_of_a_day_builds_fresh(self):
        self.assertEqual(gate()[:2], (False, ''))

    def test_a_manual_run_builds_without_looking_at_earlier_attempts(self):
        self.assertEqual(gate('workflow_dispatch', rows=('generation-' + TODAY,))[:2], (False, ''))

    def test_a_day_that_already_has_an_upload_is_closed_for_every_trigger(self):
        for event in ('schedule', 'workflow_dispatch'):
            self.assertTrue(gate(event, rows=('longform-' + TODAY,))[0], event)

    def test_a_dry_run_may_try_a_format_on_a_day_that_already_has_its_upload(self):
        rows = ('longform-' + TODAY,)
        self.assertEqual(decide('workflow_dispatch', TODAY, '', lambda key: key in rows, [], lambda run_id: True, True)[:2], (False, ''))
        self.assertTrue(decide('workflow_dispatch', TODAY, '', lambda key: key in rows, [], lambda run_id: True, False)[0])
        self.assertTrue(decide('schedule', TODAY, '', lambda key: key in rows, [], lambda run_id: True, True)[0])   # the schedule is never a dry run

    def test_only_a_manual_run_without_publish_is_a_dry_run(self):
        import inspect
        from longform_system import gate as module
        source = inspect.getsource(module.main)
        self.assertIn("os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch' and os.environ.get('INPUT_PUBLISH', '') != 'true'", source)
        workflow = (module.__file__ and __import__('pathlib').Path(module.__file__).resolve().parents[1] / '.github/workflows/daily-longform.yml').read_text(encoding='utf-8')
        self.assertIn('INPUT_PUBLISH: ${{ inputs.publish }}', workflow)

    def test_a_day_already_recorded_as_successful_is_closed_for_the_schedule(self):
        self.assertTrue(gate(last=TODAY)[0])
        self.assertFalse(gate('workflow_dispatch', last=TODAY)[0])


class SecondAttempt(unittest.TestCase):
    ROWS = ('generation-' + TODAY,)

    def test_a_failed_first_run_is_continued_from_its_draft(self):
        skip, resume, reason = gate(rows=self.ROWS, runs=[run(11, 'failure')])
        self.assertEqual((skip, resume), (False, '11'))
        self.assertIn('continuing', reason)

    def test_the_newest_failed_run_of_today_is_the_one_continued(self):
        runs = [run(13, 'cancelled', '2026-12-03T07:25:00Z'), run(12, 'failure', '2026-12-03T06:25:00Z')]
        self.assertEqual(gate(rows=self.ROWS, runs=runs)[1], '13')

    def test_a_failed_run_without_an_artifact_starts_fresh(self):
        skip, resume, reason = gate(rows=self.ROWS, runs=[run(11, 'failure')], artifacts=False)
        self.assertEqual((skip, resume), (False, ''))
        self.assertIn('fresh', reason)

    def test_a_third_attempt_continues_the_newest_failed_run(self):
        rows = self.ROWS + ('retry-' + TODAY,)
        skip, resume, reason = gate(rows=rows, runs=[run(12, 'failure', '2026-12-03T09:25:00Z'), run(11, 'failure')])
        self.assertEqual((skip, resume), (False, '12'))
        self.assertIn('attempt 3', reason)

    def test_the_day_closes_after_three_attempts(self):
        rows = self.ROWS + ('retry-' + TODAY, 'retry2-' + TODAY)
        self.assertTrue(gate(rows=rows, runs=[run(11, 'failure')])[0])

    def test_an_earlier_run_that_finished_without_failing_is_not_retried(self):
        # published=false / artifact-only runs end green with no upload; running again would spend the same tokens
        self.assertTrue(gate(rows=self.ROWS, runs=[run(11, 'success')])[0])

    def test_runs_of_other_days_do_not_count(self):
        yesterday = run(10, 'failure', '2026-12-02T06:25:00Z')
        self.assertTrue(gate(rows=self.ROWS, runs=[yesterday])[0])

    def test_the_day_is_the_korean_day_not_the_utc_day(self):
        # 15:30 UTC on the 2nd is 00:30 KST on the 3rd, so it belongs to today
        self.assertEqual(kst_day('2026-12-02T15:30:00Z'), '2026-12-03')
        self.assertEqual(kst_day('2026-12-03T06:25:00Z'), '2026-12-03')
        late = run(14, 'failure', '2026-12-02T15:30:00Z')
        self.assertEqual(gate(rows=self.ROWS, runs=[late])[1], '14')

    def test_a_manual_run_never_continues_a_scheduled_failure_by_itself(self):
        self.assertEqual(gate('workflow_dispatch', rows=self.ROWS, runs=[run(11, 'failure')])[:2], (False, ''))

    def test_the_artifact_is_only_looked_up_for_the_run_that_will_be_continued(self):
        lookup = Mock(return_value=True)
        decide('schedule', TODAY, '', lambda key: key == 'generation-' + TODAY,
               [run(13, 'success'), run(12, 'failure'), run(11, 'failure')], lookup)
        lookup.assert_called_once_with('12')


class AttemptKey(unittest.TestCase):
    def ledger(self, rows):
        ledger = Mock()
        ledger.get.side_effect = lambda key: ({}, 'sha') if key in rows else None
        return ledger

    def test_the_first_attempt_reserves_generation(self):
        self.assertEqual(attempt_key(self.ledger(()), TODAY), 'generation-' + TODAY)

    def test_the_second_attempt_reserves_retry_so_it_does_not_collide_with_the_first(self):
        self.assertEqual(attempt_key(self.ledger(('generation-' + TODAY,)), TODAY), 'retry-' + TODAY)

    def test_the_third_attempt_reserves_retry2_and_a_fourth_has_nothing_to_reserve(self):
        rows = ('generation-' + TODAY, 'retry-' + TODAY)
        self.assertEqual(attempt_key(self.ledger(rows), TODAY), 'retry2-' + TODAY)
        with self.assertRaises(RuntimeError):
            attempt_key(self.ledger(rows + ('retry2-' + TODAY,)), TODAY)

    def test_the_keys_match_what_the_gate_counts(self):
        from longform_system.gate import ATTEMPTS
        ledger = self.ledger(())
        keys = []
        for prefix in ATTEMPTS:
            keys.append(attempt_key(ledger, TODAY))
            ledger.get.side_effect = lambda key, taken=tuple(keys): ({}, 'sha') if key in taken else None
        self.assertEqual(keys, [prefix + TODAY for prefix in ATTEMPTS])


if __name__ == '__main__':
    unittest.main()
