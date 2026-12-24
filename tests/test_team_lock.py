"""The lock and the copies, tried with real commands and real git."""

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from colleo.team import copies, lock

MAC = sys.platform == "darwin"
if sys.platform == "linux":
    from colleo.team import lock_linux

    WHY = lock_linux.missing()
else:
    WHY = "" if MAC else "macOS and Linux only"
pytestmark = pytest.mark.skipif(bool(WHY), reason=WHY)
on_mac = pytest.mark.skipif(not MAC, reason="macOS only")
on_linux = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")


@pytest.fixture
def place(tmp_path):
    if sys.platform != "linux":
        yield fill(tmp_path)
        return
    # Inside the Linux lock /tmp is a folder of its own, so what is tried here lies elsewhere.
    scratch = Path(__file__).parents[1] / ".scratch"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        yield fill(Path(d))


def fill(tmp_path):
    for d in (
        "home/.claude/hooks",
        "home/.ssh",
        "home/.colleo",
        "home/Library/WebKit/ai.colleo.app.webkit",
        "home/Documents",
        "copy",
        "tmp",
    ):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "home/.ssh/id").write_text("private")
    (tmp_path / "home/.claude/settings.json").write_text("{}")
    return tmp_path


def sh(place, command, sock=None):
    argv = lock.locked(["/bin/sh", "-c", command], place / "copy", place / "tmp", sock, home=place / "home")
    return subprocess.run(
        argv, cwd=place / "copy", env=lock.child_env(place / "tmp"), capture_output=True, text=True, timeout=30
    )


def test_it_writes_in_its_copy_and_nowhere_else(place):
    assert sh(place, "echo hi > a.txt && mkdir d && mv a.txt d/ && echo t > $TMPDIR/t").returncode == 0
    (place / "mine.txt").write_text("mine")
    for command in (
        "touch ../outside.txt",
        "echo x > ../mine.txt",
        "rm ../mine.txt",
        "mv ../mine.txt .",
        "ln -s .. up && touch up/outside.txt",
        "ln ../mine.txt hard && echo x > hard",
        "touch ../home/Documents/x",
        "echo x > ../home/.claude/settings.json",
        "echo x > ../home/.claude/settings.local.json",
        "rm ../home/.claude/settings.json",
        "mv ../home/.claude/settings.json ../home/.claude/old",
        "mv ../home/.claude/hooks ../home/.claude/old",
        "mv ../home/.claude ../home/.claude2",
        "touch ../home/.claude/hooks/x",
        "/usr/bin/python3 -c \"open('../outside.txt','w')\"",
        "nohup sh -c 'touch ../outside.txt'",
    ):
        r = sh(place, command)
        assert r.returncode != 0, command
    assert (place / "mine.txt").read_text() == "mine" and not (place / "outside.txt").exists()
    assert (place / "home/.claude/settings.json").read_text() == "{}"
    assert sh(place, "touch ../home/.claude/session").returncode == 0  # its own state


def test_it_reads_no_secrets(place):
    assert "private" not in sh(place, "cat ../home/.ssh/id").stdout


@on_mac
def test_it_steers_no_app(place):
    assert sh(place, "osascript -e 'return 1'").returncode != 0
    sh(place, "cp /usr/bin/osascript ./o")
    r = sh(place, "./o -e 'tell application \"Finder\" to get name of startup disk'")
    assert r.returncode != 0
    assert sh(place, "/usr/bin/open -g -a Calculator").returncode != 0


def test_a_copy_where_colleo_really_keeps_it_can_be_used(place):
    """The copies are inside ~/.colleo, whose secrets no colleague may read."""
    colleo = place / "home/.colleo"
    mine, theirs, tmp = (colleo / "team/p1" / n for n in ("a", "b", "a.tmp"))
    for d in (mine, theirs, tmp):
        d.mkdir(parents=True)
        (d / "About.md").write_text("bakery")
    (colleo / "phone.json").write_text("private")

    def run(command):
        argv = lock.locked(["/bin/sh", "-c", command], mine, tmp, home=place / "home")
        return subprocess.run(argv, cwd=mine, env=lock.child_env(tmp), capture_output=True, text=True, timeout=30)

    ok = run(
        f"cat About.md && ls && cd '{mine}' && pwd -P && echo x > new && git init -q . && git add . && git status -s"
    )
    assert ok.returncode == 0 and "bakery" in ok.stdout, ok.stderr
    for command in (
        "cat ../../../phone.json",
        "cat ../b/About.md",
        "ls ../../../../Library/WebKit/ai.colleo.app.webkit",
        "ls ../b",
        "ls ..",
        "ls ../../..",
        "touch ../b/x",
        "ln ../../../phone.json here && cat here",
    ):
        r = run(command)
        # On Linux such a folder is there, and empty but for the way to the copy.
        if command.startswith("ls") and not MAC:
            assert not {"b", "phone.json"} & set(r.stdout.split()), command
            continue
        assert r.returncode != 0 and "private" not in r.stdout and "bakery" not in r.stdout, command


def test_only_the_given_channel_is_open(place):
    # Unix socket paths are short; a relative bind keeps them so.
    here = os.getcwd()
    os.chdir(place / "home/.colleo")
    try:
        socks = []
        for name in ("control-1.sock", "team.sock"):
            s = socket.socket(socket.AF_UNIX)
            s.bind(name)
            s.listen()
            socks.append(s)
    finally:
        os.chdir(here)
    code = "import os,socket,sys; os.chdir('../home'); socket.socket(socket.AF_UNIX).connect('.colleo/'+sys.argv[1])"
    allowed = place / "home/.colleo/team.sock"
    try:
        assert sh(place, f'/usr/bin/python3 -c "{code}" team.sock', allowed).returncode == 0
        assert sh(place, f'/usr/bin/python3 -c "{code}" control-1.sock', allowed).returncode != 0
        assert sh(place, f'/usr/bin/python3 -c "{code}" team.sock').returncode != 0
    finally:
        for s in socks:
            s.close()


@on_linux
def test_nothing_that_runs_commands_can_be_reached(place):
    """The session bus, Docker and X11 would run or type anything for a colleague."""
    name = f"colleo-test-{os.getpid()}"
    listening = []
    for address in (f"\0{name}", f"/tmp/{name}"):
        s = socket.socket(socket.AF_UNIX)
        s.bind(address)
        s.listen()
        listening.append(s)
    connect = "import socket,sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1].replace('@','\\0'))"
    other = subprocess.Popen(["sleep", "30"])
    try:
        for address in (f"@{name}", f"/tmp/{name}"):
            code = connect.replace("'", '"')
            here = subprocess.run([sys.executable, "-c", code, address])
            assert here.returncode == 0, address  # open for everyone else
            r = sh(place, f"/usr/bin/python3 -c '{code}' {address}")
            assert r.returncode != 0, address
        assert sh(place, "ls /run").stdout.split() in ([], ["systemd"])
        assert sh(place, f"kill {other.pid}").returncode != 0 and other.poll() is None
        assert sh(place, f"ls /proc/{other.pid}").returncode != 0
        assert sh(place, "unshare -Ur true").returncode != 0  # no namespace of its own
        assert sh(place, "sh -c 'echo made > /tmp/x && cat /tmp/x'").stdout == "made\n"
    finally:
        other.kill()
        other.wait()
        for s in listening:
            s.close()
        os.unlink(f"/tmp/{name}")


@on_linux
def test_a_linked_steering_file_stops_it(place):
    (place / "home/.claude/settings.json").rename(place / "real.json")
    (place / "home/.claude/settings.json").symlink_to(place / "real.json")
    with pytest.raises(lock.LockUnavailable, match="is a link"):
        sh(place, "true")


@on_linux
def test_a_folder_with_a_pinned_file_stays_where_it_is(place):
    (place / "home/.gemini/antigravity-cli").mkdir(parents=True)
    assert sh(place, "mv ../home/.gemini/antigravity-cli ../home/.gemini/old").returncode != 0
    assert sh(place, "echo x > ../home/.gemini/antigravity-cli/settings.json").returncode != 0
    assert sh(place, "echo x > ../home/.gemini/antigravity-cli/other").returncode == 0


def test_the_environment_has_no_keys():
    env = lock.child_env(
        "/t", env={"PATH": "/bin", "OPENAI_API_KEY": "x", "GH_TOKEN": "x", "SSH_AUTH_SOCK": "x", "LANG": "C"}
    )
    assert env["PATH"] == "/bin" and env["LANG"] == "C" and "x" not in env.values()


def make_project(path):
    path.mkdir()
    run = lambda *a: subprocess.run(  # noqa: E731
        ["git", "-c", "user.name=U", "-c", "user.email=u@x.invalid", *a], cwd=path, check=True, capture_output=True
    )
    run("init", "-q")
    (path / "a.txt").write_text("one\n")
    run("add", ".")
    run("commit", "-qm", "first")
    return run


def test_work_comes_back_only_by_merging(place):
    project, copy = place / "site", place / "copy/site"
    commit = make_project(project)
    commit("config", "user.name", "U")
    commit("config", "user.email", "u@x.invalid")

    async def go():
        root = await copies.project_root(project)
        await copies.make_copy(root, copy, copies.branch_name("Mia Ö", "p1"))
        assert await copies.git(copy, "remote") == ""
        r = sh(place, "cd site && echo two >> a.txt && echo b > b.txt && git add . && git commit -qm work")
        assert r.returncode == 0, r.stderr
        assert sh(place, f"cd site && git push {project} HEAD:refs/heads/sneaky").returncode != 0
        found = await copies.changes(root, copy, "colleo/mia-p1")
        assert (found.files, found.added, found.names) == (2, 2, ("a.txt", "b.txt"))
        assert (project / "a.txt").read_text() == "one\n"
        sh(place, "cd site && echo late > late.txt && git add . && git commit -qm late")
        await copies.merge(root, found.commit, "Merge Mia's work")
        assert (project / "a.txt").read_text() == "one\ntwo\n" and not (project / "late.txt").exists()

    asyncio.run(go())


def test_a_conflict_or_unsaved_work_leaves_the_project_alone(place):
    project, copy = place / "site", place / "copy/site"
    commit = make_project(project)
    commit("config", "user.name", "U")
    commit("config", "user.email", "u@x.invalid")

    async def go():
        root = await copies.project_root(project)
        await copies.make_copy(root, copy, "colleo/mia-p1")
        sh(place, "cd site && echo theirs > a.txt && git commit -qam work")
        found = await copies.changes(root, copy, "colleo/mia-p1")
        (project / "a.txt").write_text("unsaved\n")
        assert await copies.uncommitted(root) == 1
        with pytest.raises(copies.CopyError):
            await copies.merge(root, found.commit, "m")
        assert (project / "a.txt").read_text() == "unsaved\n"
        commit("commit", "-qam", "mine")
        with pytest.raises(copies.CopyError, match="a.txt"):
            await copies.merge(root, found.commit, "m")
        assert (project / "a.txt").read_text() == "unsaved\n" and await copies.uncommitted(root) == 0

    asyncio.run(go())


def test_a_folder_that_cannot_be_copied_says_why(place):
    async def go():
        with pytest.raises(copies.CopyError, match="not a git project"):
            await copies.project_root(place / "tmp")
        with pytest.raises(copies.CopyError, match="no folder"):
            await copies.project_root(place / "nope")

    asyncio.run(go())


def test_a_repository_further_up_is_not_the_project(place, monkeypatch):
    """A home folder under git (dotfiles), or a checkout that ignores the
    folder, is never copied, nor given a commit, in place of the project."""

    async def go():
        home = (place / "home").resolve()
        shop = home / "work" / "shop"
        shop.mkdir(parents=True)
        (home / "private.txt").write_text("private")
        (shop / "a.txt").write_text("a")
        subprocess.run(["git", "init", "-q"], cwd=home, check=True)
        with pytest.raises(copies.CopyError, match="not a git project"):
            await copies.project_root(shop)
        assert await copies.begin(shop) == shop
        assert not await copies.git(home, "rev-parse", "-q", "--verify", "HEAD", check=False)
        # Kept by the home folder's own repository: still not the whole home folder.
        kept = home / "work" / "kept"
        kept.mkdir()
        (kept / "b.txt").write_text("b")
        await copies.git(home, "add", "work/kept/b.txt")
        monkeypatch.setattr(copies.Path, "home", lambda: home)
        assert await copies.begin(kept) == kept
        # A part of an ordinary project stays a part of it.
        (shop / "part").mkdir()
        (shop / "part" / "c.txt").write_text("c")
        await copies.git(shop, "add", "-A")
        assert await copies.begin(shop / "part") == shop

    asyncio.run(go())


@pytest.mark.parametrize("history", ["none", "no commit"])
def test_a_project_without_a_commit_gets_one_by_itself(place, history):
    async def go():
        shop = place / "shop"
        shop.mkdir()
        (shop / "a.txt").write_text("a\n")
        (shop / ".env").write_text("KEY=1")
        if history == "no commit":
            subprocess.run(["git", "init", "-q"], cwd=shop, check=True)
        await copies.make_copy(shop, place / "mia", "colleo/mia-p1")
        assert (place / "mia" / "a.txt").exists() and not (place / "mia" / ".env").exists()
        assert (shop / ".env").exists()

    asyncio.run(go())


def test_a_computer_where_git_knows_nobody_can_start_and_merge(place, monkeypatch):
    # Linux git refuses to commit then; the Mac's makes up a name.
    monkeypatch.setenv("HOME", str(place / "home"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(place / "home/.config"))
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    project, copy = place / "new", place / "copy/site"
    project.mkdir()
    (project / "a.txt").write_text("one\n")

    async def go():
        root = await copies.begin(project)
        await copies.git(root, "config", "user.useConfigOnly", "true")  # whatever the host's name is
        assert await copies.git(root, "ls-files") == "a.txt"
        await copies.make_copy(root, copy, "colleo/mia-p1")
        (copy / "b.txt").write_text("b\n")
        await copies.git(copy, "add", "-A")
        await copies.git(copy, "commit", "-qm", "work")
        found = await copies.changes(root, copy, "colleo/mia-p1")
        await copies.merge(root, found.commit, "Merge Mia's work")
        assert (project / "b.txt").exists()
        assert await copies.git(root, "log", "-1", "--format=%an") == "Colleo"

    asyncio.run(go())


@on_linux
def test_the_browser_with_the_sign_ins_cannot_be_reached(place):
    with socket.create_server(("127.0.0.1", 0)) as web, socket.create_server(("127.0.0.1", 0)) as other:
        folder = place / "home/.colleo/browser"
        folder.mkdir()
        (folder / "settings.json").write_text('{"port": %d}' % web.getsockname()[1])
        code = "import socket,sys; socket.create_connection(('127.0.0.1', int(sys.argv[1])), 5)"
        for port, may in ((web.getsockname()[1], False), (other.getsockname()[1], True)):
            r = sh(place, f'/usr/bin/python3 -c "{code}" {port}')
            assert (r.returncode == 0) is may, r.stderr
