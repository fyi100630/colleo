"""Whole chores handed to Claude Code or AGY, and the user's order of helpers.
Real sockets on both sides; only the program itself is scripted."""

import asyncio
import json
import sys

import pytest

from colleo.config import Config
from colleo.server import chores
from colleo.team import engines
from test_task_control import Turns, session


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="whole chores run on a Mac only")


class Program(engines.Engine):
    """Plays Claude Code or AGY: each turn is a coroutine that may use the two tools."""

    id, name = "claude", "Claude Code"
    turns: list = []
    asked: list = []
    closed = 0

    async def start(self):
        pass

    async def tool(self, tool, token=None, **args):
        env = self.s.tools["env"]
        reader, writer = await asyncio.open_unix_connection(env["COLLEAGUE_SOCKET"], limit=1 << 26)
        writer.write(
            json.dumps({"token": token or env["COLLEAGUE_TOKEN"], "tool": tool, "args": args}).encode() + b"\n"
        )
        reply = json.loads(await reader.readline())
        writer.close()
        return reply

    async def turn(self, text):
        Program.asked.append(text)
        yield await Program.turns.pop(0)(self)

    async def close(self):
        Program.closed += 1


def says(text, ok=True, limit=False):
    async def turn(p):
        return engines.Finished(ok, text, limit)

    return turn


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    Program.turns, Program.asked, Program.closed = [], [], 0
    monkeypatch.setitem(chores.KINDS, "claude", Program)
    monkeypatch.setitem(chores.KINDS, "agy", Program)
    monkeypatch.setattr(chores.Chores, "missing", lambda self, spec: "")
    monkeypatch.setattr("colleo.server.team.find_engine", lambda key: f"/bin/{key}")  # not needed to be installed


def order(s, *specs, pay="ask"):
    s.cfg.chore_order, s.cfg.paid_fallback = list(specs), pay


async def ended(c, s, t):
    async with asyncio.timeout(20):
        while s.tasks.get(t["task_id"]).status != "done":
            await asyncio.sleep(0.02)
    return s.describe_mcp(s.tasks.get(t["task_id"]))


def test_a_chore_goes_through_the_gate_and_reports_what_happened(monkeypatch):
    seen = {}

    async def work(p):
        seen["look"] = (await p.tool("look"))["value"]
        seen["do"] = (await p.tool("do", lines=["click 500 500"]))["value"]
        return engines.Finished(True, "I pressed it.")

    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")
            Program.turns = [work]
            t = await s.start("press the middle", user=True)
            d = await ended(c, s, t)
            assert d["outcome"] == "completed"
            assert "jpeg" in seen["look"] and "jpeg" in seen["do"]
            assert "click 500 500 (ok" in seen["do"]["text"]
            (line, _), *_ = c.lines()
            f = s.ring.newest()
            assert line.split()[:3] == ["click", str(round(f.width / 2)), str(round(f.height / 2))]
            assert (await c.wait("say"))["text"] == "I pressed it."
            assert "press the middle" in Program.asked[0]

    asyncio.run(go())


def test_a_denied_line_stops_the_batch(monkeypatch):
    from colleo.decide.fake import FakeDecider

    seen = {}

    async def work(p):
        seen.update((await p.tool("do", lines=['note "x"', "click 1 1"]))["value"])
        return engines.Finished(True, "ok")

    async def go():
        async with session(monkeypatch, Turns(), FakeDecider({"risk": 0.0})) as (c, s):
            order(s, "agent:claude")
            Program.turns = [work]
            await ended(c, s, await s.start("go on with it", user=True))
            assert "note is not available here" in seen["text"]
            assert not c.lines()

    asyncio.run(go())


def test_another_caller_and_a_call_after_the_chore_are_refused(monkeypatch):
    async def work(p):
        Program.kept = p
        assert "unknown caller" in (await p.tool("look", token="wrong"))["error"]
        return engines.Finished(True, "ok")

    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")
            Program.turns = [work]
            await ended(c, s, await s.start("look at this", user=True))
            assert "no chore now" in (await Program.kept.tool("do", lines=["click 5 5"]))["error"]
            assert not c.lines()

    asyncio.run(go())


def test_the_same_program_stays_for_the_next_chore(monkeypatch):
    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")
            Program.turns = [says("one"), says("two")]
            await ended(c, s, await s.start("first thing here", user=True))
            engine = s.chores.engine
            await ended(c, s, await s.start("second thing here", user=True))
            assert s.chores.engine is engine and not Program.closed
        assert Program.closed == 1

    asyncio.run(go())


def test_stop_ends_the_program(monkeypatch):
    async def go():
        began = asyncio.Event()

        async def work(p):
            began.set()
            await asyncio.sleep(60)

        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")
            Program.turns = [work]
            await s.start("something long", user=True)
            await asyncio.wait_for(began.wait(), 5)
            await s.stop()
            assert Program.closed == 1 and s.chores.engine is None

    asyncio.run(go())


def test_words_said_too_late_get_one_more_turn(monkeypatch):
    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")

            async def work(p):
                s.planning.steer("the red one")
                return engines.Finished(True, "done")

            Program.turns = [work, says("the red one now")]
            await ended(c, s, await s.start("press the button", user=True))
            assert "the red one" in Program.asked[1]

    asyncio.run(go())


def test_a_used_up_plan_hands_over_to_the_next_plan_without_asking(monkeypatch):
    async def work(p):
        await p.tool("do", lines=["click 500 500"])
        return engines.Finished(False, "usage limit reached", True)

    async def go():
        model = Turns('done "finished"\n')
        async with session(monkeypatch, model) as (c, s):
            order(s, "agent:claude", "chatgpt:default")
            Program.turns = [work]
            d = await ended(c, s, await s.start("press it please", user=True))
            assert d["outcome"] == "completed"
            assert "do not repeat" in model.prompts[0] and "click 500 500" in model.prompts[0]
            assert not [e for e in c.events if e[0] == "decision.request"]
            assert "used up" in s.unusable("agent:claude")

    asyncio.run(go())


@pytest.mark.parametrize("answer,outcome", [(1, "done"), (2, None)])
def test_a_paid_key_is_asked_first(monkeypatch, answer, outcome):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def go():
        model = Turns('done "finished"\n')
        async with session(monkeypatch, model) as (c, s):
            order(s, "agent:claude", "openai:gpt")
            Program.turns = [says("usage limit reached", False, True)]
            t = await s.start("press it please", user=True)
            q = await c.wait("decision.request")
            assert "costs money" in q["prompt"] and len(q["options"]) == 2
            s.resolve(q["decision_id"], (answer, None))
            d = await ended(c, s, t)
            assert bool(model.prompts) == (answer == 1)
            assert (d["outcome"] == "completed") == (outcome == "done")

    asyncio.run(go())


def test_a_paid_key_allowed_beforehand_is_not_asked(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def go():
        async with session(monkeypatch, Turns('done "finished"\n')) as (c, s):
            order(s, "agent:claude", "openai:gpt", pay="yes")
            Program.turns = [says("usage limit reached", False, True)]
            d = await ended(c, s, await s.start("press it please", user=True))
            assert d["outcome"] == "completed"
            assert not [e for e in c.events if e[0] == "decision.request"]

    asyncio.run(go())


def test_other_programs_never_get_the_users_plan(monkeypatch):
    async def go():
        async with session(monkeypatch, Turns('done "x"\n')) as (c, s):
            order(s, "agent:claude", "chatgpt:default")
            s.owner = False
            assert s.first_helper(user=False) == "chatgpt:default"
            s.owner = True
            assert s.first_helper(user=False) == "agent:claude"
            s.mode = "guide"
            assert s.first_helper() == "chatgpt:default"

    asyncio.run(go())


def test_claude_is_off_until_the_user_accepts_the_risk(monkeypatch):
    monkeypatch.undo()
    monkeypatch.delenv("COLLEO_CLAUDE_CHORES", raising=False)

    class S:
        platform = "macos"

    c = chores.Chores(S(), find=lambda _: "/bin/x")
    assert "is off" in c.missing("agent:claude")
    monkeypatch.setenv("COLLEO_CLAUDE_CHORES", "1")
    monkeypatch.setattr(chores.sys, "platform", "darwin")
    assert not c.missing("agent:claude") and not c.missing("agent:agy")


def test_specs_and_programs_are_locked_down():
    assert chores.engine_of("agent:agy:some-model") == "agy"
    assert chores.engine_of("agent:codex") is None and chores.engine_of("agy:auto") is None
    assert chores.paid("openai:gpt") and not chores.paid("colleo:x") and not chores.paid("agent:claude")
    setup = engines.Setup("claude", ".", {}, lambda a: a, {}, "sys")
    argv = chores.ClaudeChores(setup).argv()
    assert "bypassPermissions" not in argv
    assert argv[argv.index("--tools") + 1] == ""


def test_a_cloned_repo_cannot_pick_the_order(tmp_path, monkeypatch):
    from colleo.config import CWD_CONFIG_UNTRUSTED

    assert {"chore_order", "paid_fallback"} <= CWD_CONFIG_UNTRUSTED
    monkeypatch.setenv("COLLEO_CHORE_ORDER", "agent:agy, openai:x")
    from colleo.config import load_config

    assert load_config().chore_order == ["agent:agy", "openai:x"]
    assert Config().paid_fallback == "ask"


def no_lock():
    if chores.sys.platform == "linux":
        from colleo.team import lock_linux

        return lock_linux.missing()
    return "" if chores.sys.platform == "darwin" else "no lock here"


@pytest.mark.skipif(bool(no_lock()), reason=no_lock())
def test_inside_the_lock_only_colleos_tools_start(tmp_path):
    """AGY runs commands without asking in every mode: the system must stop it."""
    import subprocess
    import sys
    from pathlib import Path

    from colleo.team import lock

    def run(*argv):
        r = subprocess.run(
            lock.locked(list(argv), tmp_path, tmp_path, tools="/bin/cat"), capture_output=True, timeout=30, input=b""
        )
        return r.returncode

    readme = Path(__file__).parents[1] / "README.md"
    assert run("/bin/cat", "/etc/hosts") == 0
    if str(readme.resolve()).startswith(("/Users/", "/home/")):
        assert run("/bin/cat", str(readme)) != 0  # the user's files
    assert run("/bin/sh", "-c", "true") != 0  # another program
    assert run(sys.executable, "-I", "-m", "colleo", "chore-tools") == 0


def test_a_plan_is_written_by_the_first_helper_in_the_users_order(monkeypatch):
    """Someone with only a Google AI or Claude plan gets plans too."""
    seen = []

    async def write(p):
        seen.append(p.s.system)
        reply = await p.tool("look")
        assert "unknown caller" in reply["error"]  # it writes; it has no screen
        return engines.Finished(True, 'Here it is: {"kind": "project"}')

    async def go():
        async with session(monkeypatch, Turns('{"kind": "chore"}')) as (c, s):
            order(s, "agent:agy", "chatgpt:default")
            Program.turns = [write]
            assert await s.think("Say which kind.", "Build a website", see=False) == {"kind": "project"}
            assert "Use no tool" in seen[0] and seen[0].endswith("Say which kind.")
            assert Program.asked == ["Build a website"] and Program.closed == 1

    asyncio.run(go())


def test_a_plan_goes_to_the_next_helper_when_one_is_used_up(monkeypatch):
    model = Turns('{"kind": "chore"}')
    monkeypatch.setattr("colleo.server.work.get_provider", lambda *_: model)

    async def go():
        async with session(monkeypatch, model) as (c, s):
            order(s, "agent:agy", "openai:gpt-5", "chatgpt:default")
            s.cfg.provider = "chatgpt:default"
            Program.turns = [says("usage limit reached", ok=False, limit=True)]
            assert s.writers() == ["agent:agy", "chatgpt:default"]  # a paid key is never picked by itself
            assert await s.think("Say which kind.", "Build a website", see=False) == {"kind": "chore"}
            assert s.writers() == ["chatgpt:default"]  # it rests

    asyncio.run(go())


def test_an_unreadable_plan_is_asked_for_once_more(monkeypatch):
    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:agy")
            Program.turns = [says("Sure!"), says('{"kind": "project"}')]
            assert await s.think("Say which kind.", "Build a website", see=False) == {"kind": "project"}
            assert "JSON object only" in Program.asked[1]

    asyncio.run(go())


def test_going_round_in_circles_is_said_aloud(monkeypatch):
    seen = []

    async def work(p):
        for _ in range(4):
            seen.append((await p.tool("do", lines=["note x"]))["value"]["text"])
        return engines.Finished(True, "I could not print it: the printer is not there.")

    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")
            Program.turns = [work, work]
            await ended(c, s, await s.start("print it", user=True))
            assert "in a row" not in seen[0]
            assert "clearly different way" in seen[1] and "clearly different way" in seen[2]
            assert "tell the user what is blocking you" in seen[3]
            await ended(c, s, await s.start("print it again", user=True))
            assert "in a row" not in seen[4]  # a new chore starts fresh

    asyncio.run(go())


def test_steps_that_change_nothing_count_and_a_change_starts_over(monkeypatch):
    seen, still = [], [True, True, False, True]

    async def work(p):
        for i in range(4):
            seen.append((await p.tool("do", lines=[f"click {300 + i * 40} 500"]))["value"]["text"])
        return engines.Finished(True, "ok")

    async def go():
        async with session(monkeypatch, Turns()) as (c, s):
            order(s, "agent:claude")

            async def settle(self):
                self._last_mutating_cmd = None  # as the real one does
                return still.pop(0)

            monkeypatch.setattr("colleo.brain.loop.Brain._settle", settle)
            Program.turns = [work]
            await ended(c, s, await s.start("press it", user=True))
            assert ["in a row" in x for x in seen] == [False, True, False, False]

    asyncio.run(go())
