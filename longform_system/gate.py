"""Decides whether a workflow run builds a longform and whether it continues an earlier failed attempt.

Standard library only: the workflow runs this before it installs anything, with the runner's own python3.

A KST day gets at most three attempts (ATTEMPTS):
  1. the first scheduled slot reserves generation-<day>;
  2. after a FAILED run the next slot continues from its draft (or starts fresh when it left none) and reserves
     retry-<day>; after another failure the one after that reserves retry2-<day>;
  3. a fourth attempt cannot reserve, so the day is closed.
Only the first attempt writes a whole script; a continuation reuses the cached reviews and repairs just what failed,
which costs a fraction of the tokens, so three attempts stay inside the daily Groq allowance.
An earlier run that finished without failing (for example one that built an artifact only) is not retried: that is a
configuration question, not a transient failure, and another run would spend tokens for the same result.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
WORKFLOW = 'daily-longform.yml'
ATTEMPTS = ('generation-', 'retry-', 'retry2-')      # ledger key prefixes, in the order they are used


def kst_day(created_at):
    return datetime.fromisoformat(created_at.replace('Z', '+00:00')).astimezone(KST).date().isoformat()


def decide(event, today, last_success, exists, runs, has_draft_artifact, dry_run=False):
    """Returns (skip, resume_run, reason).

    dry_run: a manual run that publishes nothing. It may run on a day that already has its upload (that is how a new
    format is tried before the schedule relies on it): without --publish nothing can be uploaded or reserved.

    exists(key): a ledger row longform_system/state/uploads/<key>.json is present on the default branch.
    runs: completed runs of this workflow, newest first, as {'databaseId', 'conclusion', 'createdAt'}.
    has_draft_artifact(run_id): that run still has an unexpired longform-* artifact.
    """
    if exists('longform-' + today) and not (dry_run and event != 'schedule'):      # the schedule always publishes, so never a dry run
        return True, '', f'already uploaded for {today}'
    if event != 'schedule':
        return False, '', 'manual run'
    if last_success == today:
        return True, '', f'last_success_date is already {today}'
    used = [prefix for prefix in ATTEMPTS if exists(prefix + today)]
    if not used:
        return False, '', 'first attempt of the day'
    if len(used) >= len(ATTEMPTS):
        return True, '', f'all {len(ATTEMPTS)} daily attempts used for {today}'
    failed = [run for run in runs if run.get('conclusion') != 'success' and kst_day(run['createdAt']) == today]
    if not failed:
        return True, '', f'the earlier attempt of {today} did not fail, so there is nothing to retry'
    run_id = str(failed[0]['databaseId'])
    if has_draft_artifact(run_id):
        return False, run_id, f'attempt {len(used) + 1}, continuing the draft of failed run {run_id}'
    return False, '', f'attempt {len(used) + 1}, failed run {run_id} left no artifact so it starts fresh'


def gh(*args):
    run = subprocess.run(['gh', *args], capture_output=True, text=True, encoding='utf-8')
    return run.returncode, run.stdout


def main():
    repo = os.environ['GITHUB_REPOSITORY']
    today = datetime.now(KST).date().isoformat()
    try:
        with open('longform_system/state/last_success_date.txt', encoding='utf-8') as handle:
            last = handle.read().strip()
    except OSError:
        last = ''

    def exists(key):
        # The checkout is the commit the schedule fired on; a reservation made since then is only in the API.
        return gh('api', f'repos/{repo}/contents/longform_system/state/uploads/{key}.json')[0] == 0

    def has_draft_artifact(run_id):
        code, out = gh('api', f'repos/{repo}/actions/runs/{run_id}/artifacts')
        if code != 0:
            return False
        return any(a['name'].startswith('longform-') and not a['expired'] for a in json.loads(out)['artifacts'])

    runs = []
    if os.environ['GITHUB_EVENT_NAME'] == 'schedule':
        code, out = gh('run', 'list', '-R', repo, '--workflow', WORKFLOW, '--event', 'schedule', '--status', 'completed',
                       '--limit', '30', '--json', 'databaseId,conclusion,createdAt')
        runs = json.loads(out) if code == 0 else []
    dry_run = os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch' and os.environ.get('INPUT_PUBLISH', '') != 'true'
    skip, resume_run, reason = decide(os.environ['GITHUB_EVENT_NAME'], today, last, exists, runs, has_draft_artifact, dry_run)
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
        out.write(f'skip={"true" if skip else "false"}\nresume_run={resume_run}\n')
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
        out.write(f'Gate ({today} KST): {"skip" if skip else "build"}: {reason}\n')
    print(skip, resume_run, reason, flush=True)


if __name__ == '__main__':
    sys.exit(main())
