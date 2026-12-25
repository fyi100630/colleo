"""On Colleo's own screen nobody watches, and without a decider of its own the
offline one says 0.5 to every "is it done?": the calculator showed 5×12 and the
task ended as done with "12×7=84". There the model has to compare the screen
with its claim before it counts. Offline: fake provider, no real input."""

import asyncio

from colleo.decide.fake import FakeDecider
from colleo.decide.local import LocalDecider
from test_brain import _clicks, _live

ASKED = "nobody checked it"


def run(*replies, decider=None, **cfg):
    brain, provider, backend, _ = _live(
        list(replies),
        decider=decider or LocalDecider(),
        early_done_threshold=None,
        **{"own_screen": True, "background": True, **cfg},
    )
    result = asyncio.run(brain.run("work out 12 times 7"))
    return result, [c["messages"][1].content for c in provider.calls], backend


def test_done_after_acting_is_compared_with_the_screen_once():
    result, asked, backend = run("click 100 200\n", 'done "84"\n', 'done "84"\n')
    assert result.status == "done" and result.summary == "84" and _clicks(backend) == 1
    assert len(asked) == 3 and ASKED not in asked[1] and ASKED in asked[2]


def test_what_it_does_after_that_is_checked_again():
    result, asked, backend = run("click 100 200\n", 'done "84"\n', "click 300 400\n", 'done "84"\n', 'done "84"\n')
    assert result.status == "done" and _clicks(backend) == 2
    assert [ASKED in a for a in asked] == [False, False, True, False, True]


def test_an_answer_without_an_action_needs_no_second_look():
    result, asked, _ = run('done "a calendar"\n')
    assert result.status == "done" and len(asked) == 1


def test_a_real_judge_and_the_users_own_screen_are_as_before():
    judge = FakeDecider({"risk": 0, "step_done": 0.9})
    assert len(run("click 100 200\n", 'done "84"\n', decider=judge)[1]) == 2
    assert len(run("click 100 200\n", 'done "84"\n', own_screen=False)[1]) == 2


def test_a_bare_done_keeps_the_result_for_the_user():
    result, _, _ = run("click 100 200\n", 'done "84"\n', "done\n")
    assert result.status == "done" and result.summary == "84"
