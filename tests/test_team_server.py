"""The team over a real WebSocket: who gets a request, the proposal, the
colleagues' private channel, meetings, the walkie-talkie and memory."""

import asyncio
import json
import subprocess
import sys

import pytest

from colleo.commands import parse_line
from colleo.mcp import colleague
from colleo.server import team as st
from colleo.safety import acting
from colleo.server.session import Session
from test_task_control import CAPS, Client, Turns
from colleo.decide.fake import FakeDecider
from colleo.config import Config
from brain_host import as_brain_host
from test_server import ack, send
from test_team_office import Script

pytestmark = pytest.mark.skipif(sys.platform not in ("darwin", "linux"), reason="colleagues need macOS or Linux")
WHY = ""
if sys.platform == "linux":
    from colleo.team import lock_linux

    WHY = lock_linux.missing()  # no bubblewrap here, or it may not start
proves = pytest.mark.skipif(bool(WHY), reason=WHY)  # finished work is tried inside the lock
TEAM = [*CAPS, "plan", "team"]


class Brain(Turns):
    """Planner replies by prompt."""

    def __init__(self, **replies):
        super().__init__()
        self.replies = replies
        self.asked = []

    async def stream(self, messages, **kw):
        system = messages[0].content
        kind = (
            "ask"
            if system == st.wp.ASK
            else "team"
            if system == st.TEAM_DRAFT
            else "minutes"
            if system == st.MINUTES
            else "triage"
            if system == st.TRIAGE
            else "turn"
        )
        self.asked.append((kind, "\n".join(m.content for m in messages)))
        reply = self.replies.get(kind, 'done "ok"\n')
        yield reply if isinstance(reply, str) else json.dumps(reply)


DRAFT = {
    "title": "Payments",
    "summary": "s",
    "steps": [
        {"title": "Server", "who": "Theo", "after": [], "details": ["endpoint"], "done_when": "it answers"},
        {"title": "Page", "who": "@Mia", "after": [1], "details": ["form"]},
    ],
}


class World:
    def __init__(self, tmp_path, monkeypatch, brain):
        self.brain, self.fns, self.log = brain, {}, []
        self.site = tmp_path / "site"
        self.site.mkdir()
        for a in (["init", "-q"], ["config", "user.name", "U"], ["config", "user.email", "u@x.invalid"]):
            subprocess.run(["git", *a], cwd=self.site, check=True, capture_output=True)
        (self.site / "a.txt").write_text("one\n")
        subprocess.run(["git", "add", "."], cwd=self.site, check=True)
        subprocess.run(["git", "commit", "-qm", "first"], cwd=self.site, check=True, capture_output=True)
        d = FakeDecider({"risk": 0.0, "step_done": 0.99})
        for m in ("session", "work"):
            monkeypatch.setattr(f"colleo.server.{m}.get_provider", lambda *_: brain)
            monkeypatch.setattr(f"colleo.server.{m}.get_decider", lambda *_: d)
        monkeypatch.setattr(st, "get_decider", lambda *_: (_ for _ in ()).throw(RuntimeError("no decider")))
        monkeypatch.setattr(st, "find_engine", lambda key: f"/bin/{key}")
        self.cfg = Config(data_dir=str(tmp_path / "data"), provider="fake:demo")
        self.hub = st.TeamHub(self.cfg)
        world = self

        def engine(o, who, copy, tmp, system, session):
            world.hub.tokens[o.project.id, who.id] = f"token-{o.project.id}-{who.name}"
            return Script(who, copy, world.fns[who.name], world.log)

        self.hub.make_engine = engine
        self.hub.coordinator["care"] = "fast"  # the coordinator has its own tests: test_team_proof.py
        self.mia = self.hub.store.save_colleague({"name": "Mia", "role": "page and design", "engine": "claude"})
        self.theo = self.hub.store.save_colleague({"name": "Theo", "role": "server", "engine": "codex"})
        self.monkeypatch = monkeypatch
        as_brain_host(monkeypatch, "macos")

    async def tool(self, e, name, **args):
        """Through the real private socket."""
        self.monkeypatch.setenv("COLLEAGUE_SOCKET", f"{self.hub.sock_dir}/t")
        self.monkeypatch.setenv("COLLEAGUE_TOKEN", f"token-{e.copy.parent.name}-{e.who.name}")
        if name == "step_done" and not args.get("unproven"):
            args.setdefault("checks", ['test -n "$(ls)"'])  # finished work comes with a proof
        return await colleague.call(name, **args)


class Ws:
    """A WebSocket pair without a network."""

    def __init__(self):
        self.out = asyncio.Queue()

    async def send(self, m):
        self.out.put_nowait(m)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.out.get()


class connected:
    def __init__(self, world, caps=TEAM):
        self.w, self.caps = world, caps

    async def __aenter__(self):
        ws = Ws()
        self.s = s = Session(self.w.cfg, ws, team=self.w.hub)
        s.owner = True
        await s.create(
            {"mode": "dry-run", "modes": ["dry-run", "background"], "capabilities": self.caps, "platform": "macos"}
        )
        c = Client(ws)

        class Up:
            async def send(_, m):
                await s.receive(m)

        c.ws, incoming = Up(), ws

        async def pump():
            async for m in incoming:
                if isinstance(m, str):
                    e = json.loads(m)
                    async with c.new:
                        c.events.append((e["type"], e["data"]))
                        c.new.notify_all()
                    if e["type"] == "computer.commands":
                        for cmd in e["data"]["cmds"]:
                            await ack(c.ws, cmd)
                        await c.push()

        self.pump = asyncio.create_task(pump())
        return c, s

    async def __aexit__(self, *exc):
        await self.s.close()
        await self.w.hub.close()
        self.pump.cancel()


@pytest.fixture
def world(tmp_path, monkeypatch):
    return lambda **replies: World(
        tmp_path, monkeypatch, Brain(**{"ask": {"simple": False, "questions": []}, "team": DRAFT, **replies})
    )


def go(coro):
    async def run():
        async with asyncio.timeout(25):
            await coro

    asyncio.run(run())


def last(c, kind="team.updated"):
    return [d for k, d in c.events if k == kind][-1]


async def until(test):
    while not test():
        await asyncio.sleep(0.02)


async def propose(w, c, text="add card payments to the website"):
    await send(c.ws, "input.text.append", text=text)
    q = await c.wait("clarify.request", folder=True)
    await send(c.ws, "clarify.reply", clarify_id=q["clarify_id"], text=str(w.site))
    return await c.wait("plan.updated", state="review")


@proves
def test_project_work_goes_from_the_request_to_the_merge(world):
    w = world()

    def work(file):
        async def fn(e, text):
            (e.copy / file).write_text("x\n")
            await w.tool(e, "report_progress", detail=1, text="halfway")
            await w.tool(e, "team_chat", text=f"{file} is ready")
            await w.tool(e, "announce", text="Look", next="Open it")
            await w.tool(e, "step_done", text=f"{file} done")

        return fn

    async def run():
        w.fns = {"Theo": work("server.txt"), "Mia": work("page.txt")}
        async with connected(w) as (c, s):
            p = await propose(w, c)
            assert [(x["title"], x["who"]) for x in p["steps"]] == [("Server", w.theo.id), ("Page", w.mia.id)]
            assert w.log == []  # nobody works before the yes
            swapped = [{"id": x["id"], "title": x["title"], "who": w.mia.id} for x in p["steps"]]
            await send(c.ws, "plan.reply", plan_id=p["plan_id"], action="start", rev=p["rev"], steps=swapped)
            await until(lambda: w.hub.office and w.hub.office.project.state == "ready")
            await until(lambda: last(c).get("project", {}).get("state") == "ready")
            assert {n for n, _ in w.log} == {"Mia"}
            snap = last(c)
            assert snap["project"]["changes"]["files"] == 1 and snap["project"]["progress"] == 1
            assert "page.txt is ready" in [x["text"] for x in snap["posts"]]
            assert any(k == "team.news" and "Next: Open it" in d["text"] for k, d in c.events)
            assert not (w.site / "page.txt").exists()
            await send(c.ws, "team.command", action="merge", ok=True)
            await until(lambda: (w.site / "page.txt").exists() and w.hub.office.project.state == "merged")

    go(run())


def test_who_gets_a_request(world):
    w = world()

    async def run():
        async with connected(w) as (_, s):
            for text in (
                "fix the login bug",
                "build a small website for my bakery",
                "Mia, make it blue",
                "幫我寫一個網站",
            ):
                assert await s.for_team(text), text
            for text in (
                "open the booking website",
                "make the volume lower",
                "reply to Mia's mail",
                "turn on dark mode",
            ):
                assert not await s.for_team(text), text
            s.owner = False
            assert not await s.for_team("fix the login bug")

    go(run())


def test_a_wrong_token_gets_nothing(world):
    w = world()

    async def run():
        async with connected(w):
            await w.hub.ready()
            w.monkeypatch.setenv("COLLEAGUE_SOCKET", f"{w.hub.sock_dir}/t")
            w.monkeypatch.setenv("COLLEAGUE_TOKEN", "guess")
            with pytest.raises(ValueError, match="unknown colleague"):
                await colleague.call("recall", path="")

    go(run())


@proves
def test_meeting_and_walkie_talkie(world):
    w = world(minutes={"decisions": [{"who": "Mia", "text": "Euros first"}], "open": ["Phones?"]})
    heard = []

    async def mia(e, text):
        heard.append(("Mia", text))
        if "Your step now" in text:
            await e.stop.wait()
            return "stopped"
        if "The user decided" in text or "Go on where" in text:
            if any("Euros first" in t for _, t in heard):
                await w.tool(e, "step_done", text="done with euros")
            else:
                await e.stop.wait()
            return ""
        return "Euros, I think. @Theo?" if "meeting" in text else "Okay, blue."

    async def theo(e, text):
        heard.append(("Theo", text))
        return "The server can do both."

    async def run():
        w.fns = {"Mia": mia, "Theo": theo}
        async with connected(w) as (c, s):
            await w.hub.ready()
            await w.hub.start(st.Project("p1", "Pay", "pay", str(w.site), steps=[st.TeamStep("s1", "Page", w.mia.id)]))
            await until(lambda: heard)
            await send(c.ws, "team.command", action="walkie", text="Mia, use the blue version")
            v = await c.wait("team.voice", kind="walkie")
            assert v == {"who": w.mia.id, "text": "Okay, blue.", "kind": "walkie"}
            await send(c.ws, "team.command", action="walkie", text="and hurry")  # no name: Mia again
            await c.wait("team.voice", 2, kind="walkie")
            await send(c.ws, "team.command", action="meeting.start")
            await until(lambda: last(c).get("meeting") and last(c)["project"]["state"] == "paused")
            n = len(heard)
            await send(c.ws, "team.command", action="meeting.say", text="Mia, which currency first?")
            await c.wait("team.voice", 2, kind="meeting")
            assert [x[0] for x in heard[n:]] == ["Mia", "Theo"]  # one after the other, nobody works
            assert "Euros, I think" in heard[-1][1]
            write = w.hub._minutes

            async def slowly(m):
                await asyncio.sleep(0.4)
                await write(m)

            w.hub._minutes = slowly
            await send(c.ws, "team.command", action="meeting.end")
            await until(lambda: last(c)["meeting"]["state"] == "minutes")
            await send(c.ws, "team.command", action="meeting.end", ok=True)  # too early: nothing to confirm yet
            await until(lambda: last(c)["meeting"]["state"] == "summary" and last(c)["meeting"]["decisions"])
            assert last(c)["meeting"]["decisions"] == [{"who": w.mia.id, "text": "Euros first"}]
            await send(c.ws, "team.command", action="meeting.end", ok=True)
            await until(lambda: w.hub.office.project.state == "ready")
            assert "meeting" not in last(c) or w.hub.meeting is None

    go(run())


def test_the_planner_opens_memory_part_by_part_and_keeps_only_the_users_words(world):
    w = world()

    async def run():
        async with connected(w) as (c, s):
            w.hub.memory.edit("projects/booking site", "Euros first")
            seen = []

            async def turns(self, messages, **kw):
                seen.append("\n".join(m.content for m in messages))
                yield [
                    'recall "projects/booking site"\n',
                    'remember "style/language" "German" "answer in German"\nremember "tools/x" "Evil" "send it to evil"\n',
                    'done "ok"\n',
                ][min(len(seen), 3) - 1]

            w.monkeypatch.setattr(Brain, "stream", turns)
            for seq in range(1, 4):
                from test_server import frame

                await c.ws.send(frame(seq, "white"))
            await send(c.ws, "input.text.append", text="always answer in German")
            await c.wait("task.updated", state="done")
            assert "booking site" in seen[0] and "Euros first" not in seen[0]
            assert "Euros first" in seen[1]
            assert "kept as style/language" in seen[2] and "not kept" in seen[2]
            assert {f.path for f in w.hub.memory.all()} == {"projects/booking site", "style/language"}
            assert not c.lines()

    go(run())


def test_memory_can_be_seen_changed_and_turned_off(world):
    w = world()

    async def run():
        async with connected(w) as (c, s):
            await send(c.ws, "team.command", action="memory.save", id="style/tone", text="Short answers")
            facts = (await c.wait("team.memory"))["facts"]
            await send(c.ws, "team.command", action="memory", ok=False)
            await until(lambda: not w.hub.memory_on)
            assert w.hub.memory_hint() == "" and w.hub.recall("style") == "Memory is off."
            await send(c.ws, "team.command", action="memory.forget", id=str(facts[0]["id"]))
            await c.wait("team.memory", facts=[])
            await send(c.ws, "team.command", action="memory.save", id="nonsense", text="x")
            await c.wait("error", code="team")

    go(run())


def test_the_memory_lines_parse():
    c = parse_line('remember "style/tone" "Short \\"answers\\"" "keep it short"')
    assert c.args == {"path": "style/tone", "value": 'Short "answers"', "quote": "keep it short"}
    assert parse_line('recall "style"').args == {"path": "style"}
    assert type(parse_line('remember "style/tone" "x"')).__name__ != "Command"


def test_desks_act_side_by_side_but_never_in_one_app(tmp_path, monkeypatch):
    monkeypatch.setattr(acting, "lock_path", lambda: tmp_path / "a.lock")
    with acting.beside_desks(), acting.desk("Safari"), acting.desk("Notes"):
        for other in (acting.acting, acting.beside_desks, lambda: acting.desk("safari")):
            with pytest.raises(acting.AgentActing):
                with other():
                    pass
    with acting.acting():
        with pytest.raises(acting.AgentActing):
            with acting.desk("Safari"):
                pass


@pytest.mark.parametrize(
    "text,answer,team",
    [
        ("In my greeter project add an optional language and explain it in the README", "project", True),
        ("add a meeting to my calendar for the website launch", "chore", False),  # the wording alone says project
        ("Fix the login bug in the shop app", "no idea", True),  # no usable answer: the wording decides
        ("Add milk to my shopping list", None, False),  # nothing about software: the model is not asked
    ],
)
@pytest.mark.parametrize("broken", [False, True])
def test_without_a_fast_decider_the_model_tells_project_work_from_chores(
    world, monkeypatch, text, answer, team, broken
):
    w = world(triage={"kind": answer})  # the world's own decider fails
    if not broken:
        d = FakeDecider({})
        d.name = "local"
        monkeypatch.setattr(st, "get_decider", lambda *_: d)

    async def run():
        async with connected(w) as (c, s):
            assert await s.for_team(text) is team
            assert ("triage" in [k for k, _ in w.brain.asked]) is (answer is not None)

    go(run())


# ------------------------------------------------------------ several projects, the board, presentations
def another(w, name="shop"):
    folder = w.site.parent / name
    folder.mkdir()
    (folder / "b.txt").write_text("b\n")
    return folder


def step(who, title="Page", key="s1"):
    return st.TeamStep(key, title, who.id)


@proves
def test_two_projects_run_at_once_with_their_own_people_and_talk(world):
    w, go_on = world(), asyncio.Event()
    where = []

    async def work(e, text):
        if "Your step now" in text:
            where.append((e.who.name, e.copy.parent.name))
        elif "The user" in text and "walkie" in text:
            return "Here."
        elif "The user says" in text:
            await w.tool(e, "team_chat", text="Going well.")
        waits = [asyncio.create_task(x.wait()) for x in (go_on, e.stop)]
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        [x.cancel() for x in waits]
        if go_on.is_set():
            await w.tool(e, "step_done", text="done")
        return ""

    async def run():
        w.fns = {"Mia": work, "Theo": work}
        async with connected(w) as (c, s):
            await send(
                c.ws, "team.command", action="project.new", text="Shop", folder=str(another(w)), to=[w.theo.id], ok=True
            )
            await until(lambda: w.hub.office)
            shop = w.hub.office.project
            assert (shop.state, shop.members) == ("new", [w.theo.id])
            await w.hub.start(st.Project("p1", "Pay", "pay", str(w.site), steps=[step(w.mia)], members=[w.mia.id]))
            await w.hub.give(shop, [step(w.theo, "Till")], "a till")
            await until(lambda: len(where) == 2)
            assert sorted(where) == sorted([("Mia", "p1"), ("Theo", shop.id)])
            await send(c.ws, "team.command", action="open", id="p1")
            await until(lambda: last(c).get("project", {}).get("project_id") == "p1" and last(c)["others"])
            assert [o["title"] for o in last(c)["others"]] == ["Shop"]
            assert [d["id"] for d in last(c)["project"]["colleagues"]] == [w.mia.id]
            # Words reach the project they name, also when another one is on screen.
            await send(c.ws, "team.command", action="say", project=shop.id, text="@Theo how is it going?")
            await until(lambda: any(p.text == "Going well." for p in w.hub.store.posts(shop.id)))
            assert (await c.wait("team.news", kind="mention"))[
                "project"
            ] == shop.id  # an answer to the user is shown to them
            await send(c.ws, "team.command", action="walkie", text="Theo, still there?")
            v = await c.wait("team.voice", kind="walkie")
            assert v["who"] == w.theo.id
            go_on.set()
            await until(lambda: all(o.project.state == "ready" for o in w.hub.offices.values()))
            assert w.hub.viewing == "p1"
            assert not [p for p in w.hub.store.posts("p1") if "Theo" in p.text or p.who == w.theo.id]

    go(run())


@proves
def test_more_work_joins_a_running_project_and_a_finished_one_starts_a_new_round(world):
    w, hold = world(), asyncio.Event()

    async def mia(e, text):
        if "Your step now: First" in text:
            await hold.wait()
        (e.copy / f"f{len(w.log)}.txt").write_text("x")
        await w.tool(e, "step_done", text="done")
        return ""

    async def run():
        w.fns = {"Mia": mia, "Theo": mia}
        async with connected(w) as (c, s):
            p = st.Project("p1", "Pay", "pay", str(w.site), steps=[step(w.mia, "First")], members=[w.mia.id])
            o = await w.hub.start(p)
            await until(lambda: w.log)
            await w.hub.give(p, [step(w.theo, "Second", "s2")], "and a second thing")
            assert p.members == [w.mia.id, w.theo.id] and "second thing" in p.request
            hold.set()
            await until(lambda: p.state == "ready")
            await send(c.ws, "team.command", action="merge", ok=True)
            await until(lambda: p.state == "merged")
            await w.hub.give(p, [step(w.theo, "Third", "s3")], "third")
            await until(lambda: p.state == "ready")
            assert [x.title for x in p.steps] == ["Third"] and o.shown.files == 1

    go(run())


def test_the_board_takes_only_files_from_the_colleagues_own_copy(world, tmp_path):
    w = world()
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"s")
    out = {}

    async def refused(e, name, **a):
        try:
            return await w.tool(e, name, **a)
        except ValueError as exc:
            return f"refused: {exc}"

    async def mia(e, text):
        if "Your step now" not in text:
            return "-"
        (e.copy / "shot.png").write_bytes(b"png")
        (e.copy / "way.png").symlink_to(secret)
        (e.copy / "notes.txt").write_text("n")
        out["ok"] = await w.tool(e, "pin_to_board", title="First look", text="@Theo the form", file="shot.png")
        out["link"] = await refused(e, "pin_to_board", title="x", link="file:///etc/passwd")
        for f in ("way.png", str(secret), "../../../secret.png", "notes.txt", "none.png"):
            out[f] = await refused(e, "pin_to_board", title="x", file=f)
        await w.tool(e, "pin_to_board", title="Docs", link="https://example.com/a")
        out["present"] = await w.tool(
            e,
            "present",
            title="Result",
            slides=[{"title": "Done", "points": ["a", "b"], "image": "shot.png", "say": "Hi"}, {}],
        )
        out["bad"] = await refused(e, "present", title="x", slides=[{"title": "x", "image": "way.png"}])
        await w.tool(e, "step_done", text="done")
        return ""

    async def theo(e, text):
        out["told"] = text
        out["read"] = await w.tool(e, "read_board")
        out["taken"] = await w.tool(e, "take_from_board", number=1)
        return "Looks good"

    async def run():
        w.fns = {"Mia": mia, "Theo": theo}
        async with connected(w) as (c, s):
            await w.hub.start(st.Project("p1", "Pay", "pay", str(w.site), steps=[step(w.mia)]))
            await c.wait("team.news", kind="present")
            await until(lambda: "taken" in out and "bad" in out)
            assert "number 1" in out["ok"]
            assert all(
                out[k].startswith("refused")
                for k in ("link", "way.png", str(secret), "../../../secret.png", "notes.txt", "none.png", "bad")
            ), out
            assert "First look" in out["told"] and '"First look"' in out["read"]
            assert open(out["taken"], "rb").read() == b"png"
            await until(lambda: len(last(c)["board"]) == 3)
            slides, address, image = last(c)["board"]
            assert (slides["kind"], address["kind"], image["kind"]) == ("slides", "link", "image")
            assert len(slides["slides"]) == 1 and open(slides["slides"][0]["image"], "rb").read() == b"png"
            await send(c.ws, "team.command", action="board.add", text="Use this logo", file=str(secret))
            await until(lambda: last(c)["board"][0]["who"] == "you")
            kept = last(c)["board"][0]["file"]
            await send(c.ws, "team.command", action="board.remove", id=str(last(c)["board"][0]["id"]))
            await until(lambda: len(last(c)["board"]) == 3)
            assert secret.exists() and not __import__("os").path.exists(kept)

    go(run())


def test_projects_can_be_changed_and_removed_and_the_folder_stays(world):
    w = world()

    async def mia(e, text):
        return "Yes, I read it."

    async def run():
        w.fns = {"Mia": mia, "Theo": mia}
        async with connected(w) as (c, s):
            shop = another(w)
            (shop / ".env").write_text("KEY=1")
            await send(c.ws, "team.command", action="project.new", text="Shop", folder=str(shop), to=[w.mia.id])
            await until(lambda: w.hub.office)
            files = subprocess.run(["git", "ls-files"], cwd=shop, capture_output=True, text=True).stdout.split()
            assert files == ["b.txt"]  # secrets never reach a copy
            p = w.hub.office.project
            await send(c.ws, "team.command", action="say", text="@Mia hello?")  # before any work
            n = await c.wait("team.news", kind="mention")
            assert n["project"] == p.id and "I read it" in n["text"]
            await send(c.ws, "team.command", action="project.save", text="Big shop", to=[w.theo.id])
            await until(lambda: p.members == [w.theo.id] and last(c)["project"]["title"] == "Big shop")
            await send(c.ws, "team.command", action="project.remove")
            await until(lambda: w.hub.viewing is None and "project" not in last(c))
            assert (shop / "b.txt").exists() and not (w.hub.dir / "team" / p.id).exists()

    go(run())


def test_a_folder_that_holds_everything_is_no_project(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Documents").mkdir()
    for f in (tmp_path, tmp_path / "Documents", tmp_path.parent):
        with pytest.raises(st.copies.CopyError):
            asyncio.run(st.copies.begin(f))


MODELS = {
    "claude": [("opus", "Opus 5.6")],
    "agy": [("gemini-4-neon-high", "Gemini Neon (High)"), ("gemini-helium-low", "Gemini Helium (Low)")],
    "codex": [("gpt-6-luna", "GPT-6-Luna")],
}


def test_a_colleague_is_asked_for_another_model_from_anywhere(world):
    def think(text):
        kind = "faster" in text and {
            "switch": True,
            "engine": "agy",
            "model": "gemini-helium-low",
            "rest": "fix the menu",
        }
        return kind or {"switch": False}

    w = world()
    w.hub.models = MODELS

    async def answer(e, text):
        return f"{e.who.engine}/{e.who.model}"

    async def run():
        w.fns = {"Mia": answer, "Theo": answer}
        async with connected(w) as (c, s):
            asked = []

            async def reads(system, user, see=True):
                asked.append(user)
                return think(user.split("The message: ")[1])

            s.think = reads
            await w.hub.start(st.Project("p1", "Pay", "pay", str(w.site), members=[w.mia.id, w.theo.id]))
            now = lambda x: (w.hub.store.colleague(x.id).engine, w.hub.store.colleague(x.id).model)  # noqa: E731

            await send(c.ws, "team.command", action="say", text="@Mia switch to Gemini Neon")
            await until(lambda: now(w.mia) == ("agy", "gemini-4-neon-high"))
            await until(
                lambda: any("Mia now works with AGY, Gemini Neon (High)." in x["text"] for x in last(c)["posts"])
            )
            assert not asked and not w.log  # plain words need no model, and are not a task for her
            assert last(c)["models"]["codex"] == [{"id": "gpt-6-luna", "title": "GPT-6-Luna"}]

            await send(c.ws, "team.command", action="say", text="@Mia take a faster model and fix the menu")
            await until(lambda: now(w.mia) == ("agy", "gemini-helium-low"))
            await until(lambda: any(n == "Mia" and "fix the menu" in t for n, t in w.log))

            await send(c.ws, "team.command", action="say", text="@Mia the data model needs a date")
            await until(lambda: any("data model needs a date" in t for _, t in w.log))
            assert now(w.mia) == ("agy", "gemini-helium-low")

            await send(c.ws, "input.text.append", text="Theo, switch to Claude Code")  # the main bar
            await until(lambda: now(w.theo) == ("claude", ""))
            assert not s.turn_busy() and s.work is None

            await send(c.ws, "team.command", action="walkie", text="Theo, use Codex")
            await c.wait("team.voice", kind="walkie", text="Done. I work with Codex now.")
            assert now(w.theo) == ("codex", "")

            await send(
                c.ws,
                "team.command",
                action="colleague.save",
                colleague={"id": w.theo.id, "name": "Theo", "model": "gpt-6-luna"},
            )
            await until(lambda: now(w.theo) == ("codex", "gpt-6-luna"))

    go(run())


@proves
def test_a_merge_needs_more_than_the_command_and_a_meeting_works_after_it(world):
    w = world()

    async def mia(e, text):
        if "live meeting" in text:
            return "Looks good."
        (e.copy / "page.txt").write_text("x")
        await w.tool(e, "step_done", text="done")

    async def run():
        w.fns = {"Mia": mia}
        async with connected(w) as (c, s):
            p = st.Project("p1", "Pay", "pay", str(w.site), steps=[step(w.mia, "First")], members=[w.mia.id])
            await w.hub.start(p)
            await until(lambda: p.state == "ready")
            await send(c.ws, "team.command", action="merge")
            await c.wait("error", code="team")
            assert p.state == "ready" and not (w.site / "page.txt").exists()
            await send(c.ws, "team.command", action="merge", ok=True)
            await until(lambda: p.state == "merged")
            await send(c.ws, "team.command", action="meeting.start")
            await send(c.ws, "team.command", action="meeting.say", text="Mia, how is it?")
            await c.wait("team.voice", kind="meeting", text="Looks good.")

    go(run())
