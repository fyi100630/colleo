"""Work counts as done only when Colleo ran its proof, and somebody who did
not do it looks at the whole. A promise in the chat is not work."""

import asyncio
import sys

import pytest

from colleo.server.dispatch import BLOCKED
from colleo.server.team import TeamHub, own_place
from colleo.team import checks, coordinator
from colleo.team import office as of
from colleo.team.engines import Finished
from colleo.team.store import Colleague, TeamStep, TeamStore, addressed
from tests.test_team_office import run, until, world  # noqa: F401

mac = pytest.mark.skipif(sys.platform == "win32", reason="colleagues need macOS")
WHY = "" if sys.platform == "darwin" else "there is no lock"
if sys.platform == "linux":
    from colleo.team import lock_linux

    WHY = lock_linux.missing()  # no bubblewrap here, or it may not start
locked = pytest.mark.skipif(bool(WHY), reason=WHY)


def test_commands_that_prove_nothing_are_not_proof():
    assert checks.wanted(["true", "echo ok", "ls -la", "echo a && echo b", "npm test || true", "pytest; exit 0"]) == []
    assert checks.wanted(["pytest -q", "pytest -q", " ", 3]) == ["pytest -q", "3"]
    assert checks.wanted("test -s a.txt") == ["test -s a.txt"]
    assert checks.wanted(None) == []


def test_met_without_a_test_is_not_met():
    got = coordinator.items(
        [
            {"what": "Pay", "result": "met", "how": ""},
            {"what": "Codes", "result": "met", "how": "scanned one", "command": "pytest"},
            {"what": "Sound", "result": "great"},
            {"result": "met"},
            "x",
        ]
    )
    assert [x["result"] for x in got] == ["unsure", "met", "unsure"]


def test_a_request_can_name_several_people():
    a, b = Colleague("a", "Mia"), Colleague("b", "Theo")
    team = [a, b]
    assert addressed("Mia, Theo, build a site", team) == (["a", "b"], "build a site")
    assert addressed("Hey Mia and Theo: build it", team) == (["a", "b"], "build it")
    assert addressed("Mia、Theo，做一個網站", team) == (["a", "b"], "做一個網站")
    assert addressed("Mia, use the blue, please", team) == (["a"], "use the blue, please")
    assert addressed("Mia and I talked", team)[0] == []


def test_the_folder_the_user_named_is_a_folder_of_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path.resolve()
    root = home / "projects" / "bakery"
    root.mkdir(parents=True)
    assert own_place("~/projects/heist", root) == home / "projects" / "heist"
    for bad in (
        None,
        "",
        "~",
        "~/projects",
        "~/projects/bakery",
        "~/projects/bakery/x",
        "~/.ssh/x",
        "~/Library/x",
        "/etc/x",
        "x",
        "~/a/../../b",
    ):
        assert own_place(bad, root) is None, bad


def test_the_reasons_are_the_true_ones():
    assert "Stop" in BLOCKED["input_stopped"]
    assert not any("switch to Drive" in x for x in BLOCKED.values())


def office(w, care="fast", judge=None, results=None):
    """`results`: what a command gives, else it passes when its file is there."""
    o = w.build()
    w.commands = []

    async def ran(who, command):
        w.commands.append((who, command))
        if results is not None:
            return checks.Check(command, results.pop(0), "out")
        return checks.Check(command, (o.place(who) / command).exists(), "no such file")

    o.run, o.judge, o.settings = ran, judge, lambda: {"care": care, "engine": "", "model": ""}
    return o


@mac
def test_a_step_stays_open_until_its_proof_passes(world):  # noqa: F811
    w = world

    async def go():
        o = office(w)
        turns = []

        async def mia(e, text):
            turns.append(text)
            if len(turns) == 1:
                await o.tool(e.who.id, "step_done", {"text": "all perfect"})
            elif len(turns) == 2:
                await o.tool(e.who.id, "step_done", {"text": "all perfect", "checks": ["page.txt"]})
            else:
                (e.copy / "page.txt").write_text("x")
                await o.tool(e.who.id, "step_done", {"text": "works", "checks": ["page.txt"]})

        w.fns = {"Mia": mia}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        assert "not proven" in turns[1] and "no such file" in turns[2] and len(turns) == 3
        step = o.snapshot()["steps"][0]
        assert step["proof"] == "passed" and step["checks"] == ["page.txt"] and step["note"] == "works"

    run(go())


@mac
def test_work_without_a_test_says_so(world):  # noqa: F811
    w = world

    async def go():
        o = office(w)

        async def mia(e, _):
            await o.tool(e.who.id, "step_done", {"text": "drawn", "unproven": "a drawing needs eyes"})

        w.fns = {"Mia": mia}
        await o.open(w.project(TeamStep("s1", "Logo", w.mia.id)))
        await o.running
        step = o.snapshot()["steps"][0]
        assert step["proof"] == "none" and step["unproven"] == "a drawing needs eyes" and w.commands == []

    run(go())


@mac
def test_the_user_decides_when_the_proof_keeps_failing(world):  # noqa: F811
    w = world

    async def go():
        o = office(w, results=[False] * of.PROOFS)

        async def mia(e, _):
            await o.tool(e.who.id, "step_done", {"text": "done", "checks": ["pytest"]})

        w.fns = {"Mia": mia}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await until(lambda: o.asks)
        ask = next(iter(o.asks.values()))
        assert "does not pass" in ask.prompt
        await o.decide(ask.id, "Count it as finished")
        await o.running
        step = o.snapshot()["steps"][0]
        assert step["proof"] == "none" and "user" in step["unproven"]

    run(go())


@mac
def test_the_coordinator_sends_work_back_and_looks_again(world):  # noqa: F811
    w = world

    async def go():
        o = office(w, "balanced")
        looks = []

        async def mia(e, text):
            name = "codes.txt" if "real codes" in text.split("Your step now")[1] else "page.txt"
            (e.copy / name).write_text("x")
            await o.tool(e.who.id, "step_done", {"text": "perfect", "checks": [name]})

        async def check(e, text):
            looks.append(text)
            real = (e.copy / "codes.txt").exists()
            o.coordinator.said = coordinator.items(
                [
                    {"what": "A page", "result": "met", "how": "opened it", "command": "page.txt"},
                    {"what": "Codes", "result": "met", "how": "scanned it", "command": "codes.txt"}
                    if real
                    else {
                        "what": "Codes",
                        "result": "missing",
                        "how": "they are pictures",
                        "who": "Mia",
                        "fix": "real codes",
                    },
                ]
            )

        w.fns = {"Mia": mia, "Coordinator": check}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        p = o.snapshot()
        assert [s["title"] for s in p["steps"]] == ["Page", "real codes"]
        assert [x["result"] for x in p["report"]] == ["met", "met"] and p["checking"] == ""
        assert len(looks) == 2 and "they are pictures" in looks[1] and "add payments" in looks[0]
        assert not o.place(coordinator.ID).exists()
        assert (coordinator.ID, "codes.txt") in w.commands  # run again by Colleo

    run(go())


@mac
def test_the_coordinator_is_not_believed_either(world):  # noqa: F811
    w = world

    async def go():
        o = office(w, "balanced")

        async def mia(e, _):
            await o.tool(e.who.id, "step_done", {"text": "ok", "unproven": "no"})

        async def check(e, _):
            o.coordinator.said = coordinator.items(
                [{"what": "A", "result": "met", "how": "saw it", "command": "nothing.txt"}]
            )

        w.fns = {"Mia": mia, "Coordinator": check}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        assert o.snapshot()["report"][0]["result"] == "unsure"
        assert o.snapshot()["state"] == "ready"
        assert "not everything could be tested" in w.news[-1][2]

    run(go())


@mac
@pytest.mark.parametrize("end", [Finished(False, "quota", limit=True), "", RuntimeError("gone")])
def test_a_check_that_cannot_run_is_told_and_blocks_nothing(world, end):  # noqa: F811
    w = world

    async def go():
        o = office(w, "balanced")

        async def mia(e, _):
            await o.tool(e.who.id, "step_done", {"text": "ok", "unproven": "no"})

        async def check(e, _):
            if isinstance(end, Exception):
                raise end
            return end

        w.fns = {"Mia": mia, "Coordinator": check}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        assert o.snapshot()["state"] == "ready" and o.snapshot()["report"][0]["result"] == "unsure"

    run(go())


@mac
def test_work_stops_going_back_after_some_rounds(world):  # noqa: F811
    w = world

    async def go():
        o = office(w, "balanced")

        async def mia(e, _):
            await o.tool(e.who.id, "step_done", {"text": "ok", "unproven": "no"})

        async def check(e, _):
            o.coordinator.said = coordinator.items([{"what": "A", "result": "missing", "how": "no", "fix": "do A"}])

        w.fns = {"Mia": mia, "Coordinator": check}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        assert len(o.project.steps) == 1 + coordinator.ROUNDS
        assert "still missing" in w.news[-1][2]

    run(go())


@mac
def test_a_colleague_takes_a_chat_request_on(world):  # noqa: F811
    w = world

    async def go():
        o = office(w)

        async def mia(e, text):
            if "Your step now" in text:
                (e.copy / "play.txt").write_text("x")
                await o.tool(e.who.id, "step_done", {"text": "played", "checks": ["play.txt"]})
                return None
            assert "start_work" in text
            assert "is a step" in await o.tool(e.who.id, "start_work", {"text": "Play a full round"})
            return "I play it now."

        w.fns = {"Mia": mia}
        p = w.project()
        p.state, p.steps = "new", []
        o.look(p)
        o.from_user("Play a full round", [w.mia.id])
        await until(lambda: p.state == "ready")
        assert [s.title for s in p.steps] == ["Play a full round"] and p.steps[0].checks
        assert "Play a full round" in p.request

    run(go())


@mac
@pytest.mark.parametrize("asked,steps", [(True, 1), (False, 0)])
def test_a_promise_becomes_a_step(world, asked, steps):  # noqa: F811
    w = world

    async def go():
        judged = []

        async def judge(words, answers):
            judged.append((words, answers))
            return {"work": asked, "who": "Mia", "title": "Test a round"}

        o = office(w, judge=judge)

        async def mia(e, text):
            if "Your step now" in text:
                await o.tool(e.who.id, "step_done", {"text": "ok", "unproven": "no"})
                return None
            return "I will do that right away!"

        w.fns = {"Mia": mia}
        p = w.project()
        p.state = "new"
        o.look(p)
        o.from_user("Play a full round", [w.mia.id])
        await until(lambda: judged)
        await asyncio.sleep(0.1)
        if steps:
            await until(lambda: p.state == "ready")
        assert len(p.steps) == steps and judged[0][1] == {"Mia": "I will do that right away!"}

    run(go())


@mac
def test_the_chosen_spare_takes_over_when_the_plan_is_used_up(world):  # noqa: F811
    w = world

    async def go():
        w.store.save_colleague({"id": w.mia.id, "name": "Mia", "spare": "agy", "spare_model": "gemini-4-neon-low"})
        o = office(w)
        used = []

        async def mia(e, _):
            used.append((e.who.engine, e.who.model))
            if len(used) == 1:
                return Finished(False, "quota", limit=True)
            await o.tool(e.who.id, "step_done", {"text": "ok", "unproven": "no"})

        w.fns = {"Mia": mia}
        await o.open(w.project(TeamStep("s1", "Page", w.mia.id)))
        await o.running
        assert used == [("claude", ""), ("agy", "gemini-4-neon-low")] and not o.asks
        assert w.store.colleague(w.mia.id).engine == "claude"  # the user's own choice is untouched

    run(go())


@mac
def test_a_used_up_plan_is_not_asked_again_and_again(world):  # noqa: F811
    w = world

    async def go():
        o = office(w)
        asked = []

        async def mia(e, _):
            asked.append(1)
            return Finished(False, "quota", limit=True)

        w.fns = {"Mia": mia, "Theo": mia}
        p = w.project()
        p.state = "ready"
        o.look(p)
        o.from_user("Hello?", [w.mia.id])
        await until(lambda: asked and not o.owed)
        for _ in range(3):
            o.tell(w.mia.id, "Theo says: hi")
            await asyncio.sleep(0.05)
        assert len(asked) == 1

    run(go())


@locked
def test_the_proof_runs_for_real_inside_the_lock(tmp_path):
    copy, tmp = tmp_path / "copy", tmp_path / "tmp"
    copy.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}

    async def go():
        (copy / "a.txt").write_text("x")
        assert (await checks.run("test -s a.txt", copy, tmp, env)).ok
        bad = await checks.run("echo why; exit 3", copy, tmp, env)
        assert not bad.ok and bad.out == "why"
        late = await checks.run("sleep 30", copy, tmp, env, seconds=0.5)
        assert not late.ok and "stopped after" in late.out
        out = tmp_path / "outside.txt"
        wrote = await checks.run(f"echo x > {out}", copy, tmp, env)
        # On Linux /tmp in the lock is an empty one of its own, which is gone afterwards.
        assert not out.exists() and (not wrote.ok or sys.platform == "linux")
        assert (await checks.run("sleep 60 & true && test -s a.txt", copy, tmp, env, seconds=5)).ok

    run(go())


def test_the_choice_of_coordinator_is_kept(tmp_path):
    class Cfg:
        data_dir = str(tmp_path)

    hub = TeamHub(Cfg())
    assert hub.coordinator == {"care": "balanced", "engine": "", "model": ""}
    hub.set_care({"care": "thorough", "engine": "agy", "model": "gemini-4-neon-low"})
    hub.set_care({"care": "fast"})
    again = TeamHub(Cfg())
    assert again.coordinator == {"care": "fast", "engine": "agy", "model": "gemini-4-neon-low"}
    again.set_care({"engine": "rm -rf", "care": "?"})
    assert again.coordinator == {"care": "balanced", "engine": "", "model": ""}


def test_old_projects_and_colleagues_still_open(tmp_path):
    s = TeamStore(tmp_path / "t.sqlite")
    with s.db:
        s.db.execute('INSERT INTO colleagues VALUES(\'a\', \'{"id":"a","name":"Mia"}\')')
        s.db.execute(
            'INSERT INTO projects VALUES(\'p\', 1, \'{"id":"p","title":"T","request":"r","folder":"/x",'
            '"steps":[{"id":"s","title":"S","who":"a"}]}\')'
        )
    assert s.colleagues()[0].spare == "" and s.project("p").steps[0].checks == [] and s.project("p").rounds == 0
    s.close()


@mac
def test_a_command_the_user_allowed_runs_in_a_shell_this_computer_has(tmp_path):
    class Cfg:
        data_dir = str(tmp_path)

    class Office:
        class project:
            folder = str(tmp_path)

    (tmp_path / "a.txt").write_text("one")
    assert asyncio.run(TeamHub(Cfg())._command(Office, "cat a.txt; exit 3")) == "exit code 3\none"
