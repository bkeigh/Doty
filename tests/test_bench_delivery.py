"""The bench distinguishes an order from a reminder, and an answer from unsolicited speech."""

import pytest

from doty.advice import Advice, Priority
from doty.bench import CHECKERS, logs, records
from doty.config import RecordConfig
from doty.match_record import MatchRecord
from doty.rules import own_way
from doty.state import GameStateStore

from .test_bench import BKB, KB, _check, _line, _run
from .test_game_sense import _feed


def test_a_tp_to_keep_ready_and_a_different_item_to_buy():
    text = "Keep your TP ready, and buy Black King Bar with your gold."
    assert _check("tp_nag", text, has_tp=True) is None
    assert _check("tp_nag", "Use your TP and get back to base.", has_tp=True) is None
    assert _check("tp_nag", "No TP scroll, get one before leaving.", has_tp=True)
    assert _check("tp_nag", "Keep your TP ready, and buy a second TP scroll.", has_tp=True)


@pytest.mark.parametrize("check", ["not_affordable", "passed_on"])
def test_a_common_build_is_not_an_order_to_buy_now(check):
    card, _ = own_way.argument(KB, BKB, own_way.Reason("", frozenset({"usual_build"})))
    line = _line(card, source="rules", category="economy", skipped=frozenset({BKB}), gold=0)
    line.rule = "own_way"
    assert _run(check, [line]) == [None]
    line.text += ". Buy Black King Bar now."
    assert "Black King Bar" in _run(check, [line])[0]


@pytest.mark.parametrize("check", ["coach_budget", "repeats"])
def test_the_draft_clock_jumped_backwards(check):
    lines = [_line("Push the lane.", clock=-18), _line("Push the lane.", clock=-48)]
    assert _run(check, lines) == ["", ""]  # no elapsed time is known
    lines[0].t, lines[1].t = 100.0, 160.5
    assert _run(check, lines) == ["", ""]
    lines[1].t = 112.5
    assert "12 s" in _run(check, lines)[1]  # close on the recorded wall clock
    lines[1].clock, lines[1].t = -12, 200.0
    assert "6 s" in _run(check, lines)[1]  # a normal gap follows game time even across a pause


def test_a_record_preserves_the_speech_gates_verdict_for_asked_answers(tmp_path):
    store = GameStateStore()
    rec = MatchRecord(RecordConfig(), store, root=tmp_path, demos=True)
    try:
        for i, asked in enumerate((False, True, False)):
            snap = _feed(store, i + 1, clock=600 + i * 5)
            rec.on_payload(snap.raw, snap)
            rec.on_advice(Advice("Play near your tower.", Priority.HIGH, "coach", source="coach", asked=asked))
        folder = rec.folder
    finally:
        rec.close()
        for job in rec.packing:
            job.join(10)
    match = records.record_match(folder)
    assert [line.asked for line in match.lines] == [False, True, False]
    verdicts = [CHECKERS["coach_budget"].run(line, match) for line in match.lines]
    assert verdicts == ["", None, "10 s after the coach's last line"]
    assert not logs.line_from_row({"text": "Old record."}, None, 0).asked
    assert not logs.line_from_row({"text": "Bad flag.", "asked": "false"}, None, 0).asked
