"""A colleague's own copy of a project, and bringing its work back.

A copy is a full local clone, not a worktree: a worktree shares the project's
.git, and writing there would reach the user's real folder. The copy has no
remote. Colleo fetches the finished work into a branch of the project and
merges it only after the user said yes.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

GIT_S = 120


class CopyError(RuntimeError):
    """The project cannot be copied or merged; the message is for the user."""


@dataclass(frozen=True)
class Changes:
    files: int
    added: int
    removed: int
    names: tuple[str, ...]
    commit: str = ""  # exactly what was shown; only this is merged


def _git() -> str:
    if sys.platform != "win32":
        return "/usr/bin/git"
    from ..providers import chatgpt

    usual = [os.path.join(os.environ.get(k) or "", "Git", "cmd") for k in ("ProgramFiles", "ProgramW6432")]
    usual.append(os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs", "Git", "cmd"))
    found = (chatgpt.find_in(d, "git") for d in [*usual, *chatgpt._path_dirs(os.environ)] if os.path.isabs(d))
    if (exe := next(filter(None, found), None)) is None:
        raise CopyError("Colleagues need Git for Windows, from git-scm.com. Install it, then try again")
    return exe


async def git(folder: Path, *args: str, check=True) -> str:
    if sys.platform == "linux" and not os.access("/usr/bin/git", os.X_OK):  # Ubuntu comes without it
        raise CopyError("Projects need git, which is not on this computer. Install it with: sudo apt install git")
    p = await asyncio.create_subprocess_exec(
        _git(),
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        *args,
        cwd=folder,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(GIT_S):
            out, err = await p.communicate()
    except BaseException:
        if p.returncode is None:
            p.kill()
            await p.wait()
        raise
    if check and p.returncode:
        raise CopyError((err or out).decode(errors="replace").strip()[-300:] or f"git {args[0]} failed")
    return out.decode(errors="replace").strip()


async def _me(root: Path) -> list[str]:
    """Who signs a commit in the user's project: the user, or Colleo when git does not know them."""
    if await git(root, "config", "user.email", check=False):
        return []
    return ["-c", "user.name=Colleo", "-c", "user.email=colleo@localhost.invalid"]


def _too_wide(folder: Path) -> bool:
    """The home folder, one above it, or one that holds everything."""
    home = Path.home().resolve()
    return (
        folder == home
        or folder in home.parents
        or (folder.parent == home and folder.name in ("Desktop", "Documents", "Downloads", "Library"))
    )


async def _root(folder: Path) -> Path | None:
    """The top of the git project `folder` belongs to. A repository further up
    counts only when it keeps files of this folder: a home folder under git
    (dotfiles) or a checkout that ignores the folder is not its project."""
    top = await git(folder, "rev-parse", "--show-toplevel", check=False)
    if not top:
        return None
    top = Path(top).resolve()
    if top == folder.resolve():
        return top
    if _too_wide(top) or not await git(folder, "ls-files", "--", ".", check=False):
        return None
    return top


async def project_root(folder: str | Path) -> Path:
    folder = Path(folder).expanduser()
    if not folder.is_dir():
        raise CopyError(f"there is no folder {folder}")
    if (root := await _root(folder)) is None:
        raise CopyError(f"{folder.name} is not a git project yet, so colleagues cannot work on a copy of it")
    return root


async def begin(folder: str | Path) -> Path:
    """Start the version history of a folder that has none, or no commit in it
    yet, so there is something to copy."""
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise CopyError(f"there is no folder {folder}")
    if _too_wide(folder):
        raise CopyError(f"{folder.name or 'This'} holds more than one project; make a folder for this one")
    if (root := await _root(folder)) is None:
        await git(folder, "init", "--quiet")
        root = folder
    if not await git(root, "rev-parse", "-q", "--verify", "HEAD", check=False):
        # Everything goes into this first commit, except litter and secrets.
        exclude = root / await git(root, "rev-parse", "--git-path", "info/exclude")
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as f:
            f.write(LITTER + ".env\n.env.*\n")
        await git(root, "add", "-A")
        await git(root, *await _me(root), "commit", "--quiet", "--allow-empty", "-m", "Start")
    return root


def branch_name(who: str, project_id: str) -> str:
    return f"colleo/{re.sub(r'[^a-z0-9]+', '-', who.lower()).strip('-') or 'colleague'}-{project_id}"


# What tests and tools leave behind never becomes part of the work, also in a
# project without a .gitignore. Files the project already tracks still count.
LITTER = "\n__pycache__/\n*.pyc\n.pytest_cache/\n.DS_Store\nnode_modules/\n.venv/\nvenv/\n"


async def make_copy(project: Path, dest: Path, branch: str) -> str:
    """Clone the project's last commit into `dest`; returns that commit."""
    if await _root(project) is None or not await git(project, "rev-parse", "-q", "--verify", "HEAD", check=False):
        await begin(project)
    base = await git(project, "rev-parse", "--verify", "HEAD", check=False)
    if not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise CopyError(f"{project.name} has no commit yet; make a first one so there is something to copy")
    if not dest.exists():
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # --no-hardlinks: a hard-linked object file would be the user's own.
        await git(dest.parent, "clone", "--quiet", "--no-hardlinks", str(project), str(dest))
        await git(dest, "remote", "remove", "origin")
        await git(dest, "checkout", "--quiet", "-B", branch, base)
        await git(dest, "config", "user.name", branch.split("/")[-1].rsplit("-", 1)[0].title())
        await git(dest, "config", "user.email", "colleague@colleo.invalid")
        with (dest / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
            f.write(LITTER)
    return base


async def uncommitted(project: Path) -> int:
    """How many files the user has changed and not committed: a copy lacks them."""
    return len((await git(project, "status", "--porcelain")).splitlines())


async def _bring(project: Path, copy: Path, branch: str) -> str:
    await git(
        project, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", str(copy), f"+HEAD:refs/heads/{branch}"
    )
    return await git(project, "rev-parse", f"refs/heads/{branch}")


async def changes(project: Path, copy: Path, branch: str) -> Changes:
    """What merging would change. The work arrives as a branch; nothing in the
    user's files changes."""
    commit = await _bring(project, copy, branch)
    rows = [r.split("\t", 2) for r in (await git(project, "diff", "--numstat", f"HEAD...{commit}")).splitlines()]
    n = lambda s: int(s) if s.isdigit() else 0  # noqa: E731
    return Changes(len(rows), sum(n(r[0]) for r in rows), sum(n(r[1]) for r in rows), tuple(r[2] for r in rows), commit)


async def patch(project: Path, commit: str, to: Path) -> str:
    """Write what merging `commit` changes, line by line, to a file."""
    to.write_text(await git(project, "diff", f"HEAD...{commit}"), encoding="utf-8")
    return str(to)


async def merge(project: Path, commit: str, message: str) -> str:
    """Merge exactly the commit the user was shown. Leaves the project as it
    was when it does not fit."""
    if await git(project, "ls-files", "--unmerged") or await git(
        project, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False
    ):
        raise CopyError(f"{project.name} is in the middle of another merge; finish that first")
    try:
        await git(project, *await _me(project), "merge", "--no-ff", "--no-edit", "-m", message, commit)
    except CopyError as exc:
        conflicts = (await git(project, "diff", "--name-only", "--diff-filter=U", check=False)).splitlines()
        if await git(project, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False):
            await git(project, "merge", "--abort")
        if conflicts:
            raise CopyError("the same lines were changed on both sides: " + ", ".join(conflicts[:5])) from None
        raise CopyError(f"git could not merge: {exc}") from None
    return await git(project, "rev-parse", "HEAD")


async def follow(copy: Path, project: Path) -> None:
    """Bring what was merged meanwhile (another colleague's work) into a copy."""
    await git(copy, "fetch", "--quiet", "--no-tags", str(project), "HEAD")
    try:
        await git(copy, "merge", "--no-edit", "FETCH_HEAD")
    except CopyError:
        await git(copy, "merge", "--abort", check=False)
        raise CopyError("the merged work conflicts with this copy") from None
