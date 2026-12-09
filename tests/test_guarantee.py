"""The channel posts twice a day, always: the slot gate and the guarantee ladder."""
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from political_shorts import pipeline as P

KST = timezone(timedelta(hours=9))
_spec = importlib.util.spec_from_file_location("slot_gate", Path(__file__).resolve().parents[1] / "scripts" / "slot_gate.py")
G = importlib.util.module_from_spec(_spec)
sys.modules["slot_gate"] = G
_spec.loader.exec_module(G)


def _kst(m, d, h, mi=0):
    return datetime(2026, m, d, h, mi, tzinfo=KST)


# ------------------------------------------------------------------------------------ slot windows
def test_slot_windows_follow_the_kst_clock():
    assert G.slot_window(_kst(9, 20, 9, 30))[0] == "morning"
    assert G.slot_window(_kst(9, 20, 3, 59))[0] == "evening"          # 03:59 still belongs to yesterday's evening
    assert G.slot_window(_kst(9, 20, 4, 0))[0] == "morning"
    assert G.slot_window(_kst(9, 20, 13, 59))[0] == "morning"
    assert G.slot_window(_kst(9, 20, 14, 0))[0] == "evening"
    assert G.slot_window(_kst(9, 20, 23, 30))[0] == "evening"
    name, a, b = G.slot_window(_kst(9, 21, 1, 0))                     # 01:00 on the 21st = evening of the 20th
    assert name == "evening" and a == _kst(9, 20, 14).timestamp() and b == _kst(9, 21, 4).timestamp()


def test_a_filled_slot_skips_and_an_empty_one_runs():
    rows = [{"published_ts": _kst(9, 20, 9, 5).timestamp()}]           # a morning post
    assert G.slot_filled(rows, _kst(9, 20, 10, 40)) == ("morning", True)     # a late morning trigger -> skip
    assert G.slot_filled(rows, _kst(9, 20, 17, 37)) == ("evening", False)    # the evening still needs its post
    rows.append({"published_ts": _kst(9, 20, 21, 41).timestamp()})
    assert G.slot_filled(rows, _kst(9, 20, 22, 30)) == ("evening", True)
    assert G.slot_filled(rows, _kst(9, 21, 2, 10)) == ("evening", True)      # after midnight, same evening
    assert G.slot_filled(rows, _kst(9, 21, 7, 37)) == ("morning", False)     # the next morning is a new slot
    assert G.slot_filled([], _kst(9, 20, 7, 37)) == ("morning", False)


def test_manual_runs_are_never_skipped(monkeypatch, tmp_path, capsys):
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("EVENT_NAME", "workflow_dispatch")
    assert G.main() == 0
    assert "skip=false" in out.read_text(encoding="utf-8")


def test_the_workflow_is_scheduled_several_times_per_slot_and_gated():
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily-short.yml").read_text(encoding="utf-8")
    crons = [ln for ln in wf.splitlines() if ln.strip().startswith("- cron:")]
    assert len(crons) >= 6                                            # GitHub drops/delays cron: never rely on one trigger
    assert not any('cron: "0 ' in c for c in crons)                    # nothing on the hour (the busiest, most delayed minute)
    assert "needs: gate" in wf and "needs.gate.outputs.skip != 'true'" in wf


# -------------------------------------------------------------------------- the guarantee ladder
class _Rep:
    def __init__(self):
        self.stories = []


def _run_ladder(monkeypatch, cache, cluster_ids, publishable, guarantee=True, do_publish=True):
    calls = []

    class Cfg:
        guarantee_publish = guarantee

    def fake_process(cid, cfg, do_pub, report, **kw):
        calls.append((cid, kw.get("relax"), kw.get("min_agent_score"), kw.get("allow_thin")))
        class O:
            status = "built"
            held = cid not in publishable
        return O()

    monkeypatch.setattr(P, "_process_story", fake_process)
    report = _Rep()
    ready = lambda: sum(1 for s in report.stories if s.status == "built" and not s.held)  # noqa: E731
    P._guarantee_publish(Cfg(), do_publish, report, cache, cluster_ids, ready, 1)
    return calls


def _sc(ai, viol=0):
    return {"quality_agent": {"score": ai}, "invariant_violations": [{"code": "x"}] * viol}


def test_ladder_tries_the_best_built_candidate_first_with_every_style_bar_waived(monkeypatch):
    cache = {1: _sc(70, 2), 2: _sc(90, 0), 3: _sc(85, 0)}
    calls = _run_ladder(monkeypatch, cache, [1, 2, 3, 4], publishable={2})
    assert calls == [(2, True, 0, True)]                              # fewest violations, then highest AI score; stops once one ships


def test_ladder_keeps_walking_when_a_candidate_is_still_unusable(monkeypatch):
    cache = {1: _sc(90), 2: _sc(85), 3: _sc(80)}
    calls = _run_ladder(monkeypatch, cache, [1, 2, 3], publishable={3})
    assert [c[0] for c in calls] == [1, 2, 3]                          # 1 and 2 were unsafe/broken -> next


def test_ladder_builds_untried_clusters_when_nothing_was_built(monkeypatch):
    calls = _run_ladder(monkeypatch, {}, [7, 8, 9], publishable={8})
    assert [c[0] for c in calls] == [7, 8] and all(c[1] is True and c[3] is True for c in calls)


def test_ladder_does_nothing_when_disabled_or_not_publishing_or_already_satisfied(monkeypatch):
    assert _run_ladder(monkeypatch, {1: _sc(90)}, [1], {1}, guarantee=False) == []
    assert _run_ladder(monkeypatch, {1: _sc(90)}, [1], {1}, do_publish=False) == []
    calls = []

    class Cfg:
        guarantee_publish = True

    monkeypatch.setattr(P, "_process_story", lambda *a, **k: calls.append(1))
    P._guarantee_publish(Cfg(), True, _Rep(), {1: _sc(90)}, [1], lambda: 1, 1)      # a story already shipped
    assert calls == []


def test_relaxed_hold_rule_blocks_only_unsafe_or_broken_files():
    import inspect
    src = inspect.getsource(P._process_story)
    assert "qr.score < _RELAX_MIN_QUALITY or _render_defect(qr)" in src and "political_safety_ok" in src
    assert P._RELAX_MIN_QUALITY == 70


def test_ladder_prefers_the_video_that_was_actually_built_best_over_an_ai_score_guess(monkeypatch):
    """Run 35513402741: an 88-point build held only by a structure check lost to a 79-point one."""
    class S:
        def __init__(self, cid, q):
            self.cluster_id, self.status, self.quality_score = cid, "built", q

    calls = []
    monkeypatch.setattr(P, "_process_story", lambda cid, *a, **k: calls.append(cid) or type(
        "O", (), {"status": "built", "held": cid != 3})())
    rep = _Rep()
    rep.stories = [S(11, 79), S(3, 88), S(2, 76)]
    cache = {11: _sc(95), 3: _sc(60, 2), 2: _sc(90), 9: _sc(99)}          # 9 was never built
    ready = lambda: sum(1 for s in rep.stories if s.status == "built" and not s.held)  # noqa: E731

    class Cfg:
        guarantee_publish = True

    rep.stories = [S(11, 79), S(3, 88), S(2, 76)]
    for s in rep.stories:
        s.held = True
    P._guarantee_publish(Cfg(), True, rep, cache, [11, 3, 2, 9], ready, 1)
    assert calls[0] == 3                                               # highest RENDERED quality first
    assert calls[:1] == [3]


def test_incident_numbers_found_by_the_research_are_not_flagged_as_invented():
    """'166종 1,431개' came from a researched article, not the seed article, and was flagged 'added-number'."""
    import inspect

    from political_shorts import script_gen as SG
    src = inspect.getsource(SG.build_script)
    assert '{titles} {summaries} {research_text}' in src and 'research_text = str(meta.get("research"' in src


# -------------------------------------------------------------------------- tier 4: stories the channel already ran
class _Out:
    def __init__(self, cid, status="skipped", reason="", held=False):
        self.cluster_id, self.status, self.reason, self.held = cid, status, reason, held


def _dup_ladder(monkeypatch, stories, cache, cluster_ids, shipped):
    calls = []
    repeats = {s.cluster_id: s.reason for s in stories if any(w in s.reason for w in ("이미 다룬 이슈", "다양성 확보"))}

    def fake_process(cid, cfg, do_pub, report, **kw):
        calls.append((cid, kw.get("allow_dup"), kw.get("relax"), kw.get("min_agent_score"), kw.get("forced_script")))
        if cid in repeats and not kw.get("allow_dup"):                    # what _process_story really does
            return _Out(cid, "skipped", reason=repeats[cid])
        return _Out(cid, "built", held=cid not in shipped)

    class Cfg:
        guarantee_publish = True

    monkeypatch.setattr(P, "_process_story", fake_process)
    report = _Rep()
    report.stories = list(stories)
    ready = lambda: sum(1 for s in report.stories if s.status == "built" and not s.held)  # noqa: E731
    P._guarantee_publish(Cfg(), True, report, cache, cluster_ids, ready, 1)
    return calls


def _skeleton(n_sources, facts):
    return {"n_sources": n_sources, "counts": {"facts": facts, "claims": 0, "interpretations": 0},
            "quality_agent": {}, "invariant_violations": []}


DUP = "이미 다룬 이슈 (12-07 20:57 게시분과 같은 인물(조희대) 관련 사안: ...)"


def test_a_day_where_every_story_is_a_repeat_still_gets_its_post(monkeypatch):
    """2026-12-09 evening: tiers 2 and 3 skipped all 8 candidates as duplicates and the slot stayed empty."""
    stories = [_Out(83, reason=DUP), _Out(3, reason=DUP), _Out(5, reason=DUP)]
    cache = {83: _skeleton(1, 2), 3: _skeleton(4, 6), 5: _skeleton(2, 9)}
    calls = _dup_ladder(monkeypatch, stories, cache, [83, 3, 5], shipped={3})
    tier4 = [c for c in calls if c[1] is True]
    assert [c[0] for c in tier4] == [3]                               # best-sourced story first, and it shipped
    assert tier4[0][2:] == (True, 0, None)                            # relaxed, AI bar waived, built for real (no forced script)


def test_tier_four_prefers_more_sources_then_more_material_then_pipeline_order(monkeypatch):
    stories = [_Out(1, reason=DUP), _Out(2, reason=DUP), _Out(3, reason=DUP), _Out(4, reason=DUP)]
    cache = {1: _skeleton(2, 3), 2: _skeleton(2, 8), 3: _skeleton(5, 1), 4: _skeleton(2, 8)}
    calls = _dup_ladder(monkeypatch, stories, cache, [4, 1, 2, 3], shipped=set())
    assert [c[0] for c in calls if c[1] is True] == [3, 4, 2]         # capped at three attempts: 5 sources, then 8 facts in pipeline order


def test_tier_four_also_takes_stories_held_back_for_theme_variety(monkeypatch):
    stories = [_Out(9, reason="최근 3일 영상 2건과 주제·인물이 겹침 (다양성 확보)")]
    calls = _dup_ladder(monkeypatch, stories, {9: _skeleton(3, 3)}, [9], shipped={9})
    assert [c[:2] for c in calls if c[1] is True] == [(9, True)]


def test_tier_four_ignores_stories_skipped_for_other_reasons(monkeypatch):
    stories = [_Out(1, reason="AI 품질 평가 미달 (87점, 3회 시도)"), _Out(2, reason="소재 부족 (출처 1개)"),
               _Out(3, status="error", reason="")]
    calls = _dup_ladder(monkeypatch, stories, {1: _skeleton(3, 3), 2: _skeleton(1, 1)}, [1, 2, 3], shipped=set())
    assert [c for c in calls if c[1] is True] == []


def test_tier_four_does_not_run_when_an_earlier_tier_already_shipped(monkeypatch):
    stories = [_Out(7, reason=DUP)]
    calls = _dup_ladder(monkeypatch, stories, {1: _sc(90), 7: _skeleton(3, 3)}, [1, 7], shipped={1})
    assert [c[0] for c in calls] == [1] and not any(c[1] for c in calls)


def test_the_duplicate_check_is_skipped_only_when_allowed(monkeypatch):
    """_process_story: a duplicate is turned away by default, and gets past the repeat check with allow_dup."""
    from contextlib import contextmanager

    @contextmanager
    def fake_connect(*a, **k):
        yield object()

    class Safety:
        passed, warnings, blocks = False, [], ["차단 사유"]          # stops the story right after the repeat check

        def to_dict(self):
            return {}

    skeleton = {"headline": "조희대 탄핵소추안 본회의 보고", "n_sources": 3, "counts": {"facts": 3}, "entities": {},
                "frame": "", "topic": "조희대", "quality_agent": {}}
    seen = {}
    monkeypatch.setattr(P, "connect", fake_connect)
    monkeypatch.setattr(P, "set_cluster_status", lambda *a, **k: None)
    monkeypatch.setattr(P, "save_script", lambda *a, **k: 1)
    monkeypatch.setattr(P, "story_signature", lambda *a, **k: {"조희대"})
    monkeypatch.setattr(P, "recent_duplicate", lambda *a, **k: (True, "12-07 게시분과 같은 인물(조희대)"))
    monkeypatch.setattr(P, "_theme_saturated", lambda *a, **k: "")
    monkeypatch.setattr(P, "review_script", lambda *a, **k: Safety())

    def fake_build(cid, cfg, skip_llm_if=None, allow_thin=False):
        seen["early_skip"] = skip_llm_if(skeleton) if skip_llm_if else None
        return dict(skeleton)

    monkeypatch.setattr(P, "build_script", fake_build)

    class Cfg:
        db_path = ":memory:"

    default = P._process_story(5, Cfg(), False, _Rep(), enforce_variety=False, min_agent_score=0, allow_thin=True)
    assert default.status == "skipped" and default.reason.startswith("이미 다룬 이슈") and seen["early_skip"] is True
    allowed = P._process_story(5, Cfg(), False, _Rep(), enforce_variety=False, min_agent_score=0, allow_thin=True,
                               allow_dup=True)
    assert allowed.status == "skipped" and allowed.reason == "차단 사유"       # got past the repeat check, stopped by safety
    assert seen["early_skip"] is False                                # and the LLM is not skipped for "already covered"
