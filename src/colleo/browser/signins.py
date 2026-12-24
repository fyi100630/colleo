"""The quick transfer: the sign-ins of the websites the user picks, copied from
their everyday browser into Colleo's own.

Only names of websites are read to show the list. Values are read after the
user picked websites, and macOS itself asks for the key first. They go from
one browser to the other over a local connection: never to a model, a log, a
command line or the internet. Nothing in the other browser changes.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from . import CHROMIUM, WEBKIT, bridge, windows
from .engine import Engine

# Folder in Application Support, and the name of its key in the Keychain.
SOURCES = {
    "chrome": ("Google Chrome", "Google/Chrome", "Chrome"),
    "arc": ("Arc", "Arc/User Data", "Arc"),
    "brave": ("Brave", "BraveSoftware/Brave-Browser", "Brave"),
    "edge": ("Microsoft Edge", "Microsoft Edge", "Microsoft Edge"),
    "vivaldi": ("Vivaldi", "Vivaldi", "Vivaldi"),
    "opera": ("Opera", "com.operasoftware.Opera", "Opera"),
    "chromium": ("Chromium", "Chromium", "Chromium"),
}
# On Linux: the folders in the home folder (a package, a snap, a Flatpak), and
# the name of the key in the keyring.
SOURCES_LINUX = {
    "chrome": ("Google Chrome", (".config/google-chrome", ".var/app/com.google.Chrome/config/google-chrome"), "chrome"),
    "brave": (
        "Brave",
        (
            ".config/BraveSoftware/Brave-Browser",
            "snap/brave/current/.config/BraveSoftware/Brave-Browser",
            ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser",
        ),
        "brave",
    ),
    "edge": ("Microsoft Edge", (".config/microsoft-edge", ".var/app/com.microsoft.Edge/config/microsoft-edge"), "chromium"),
    "vivaldi": ("Vivaldi", (".config/vivaldi", ".var/app/com.vivaldi.Vivaldi/config/vivaldi"), "chrome"),
    "opera": ("Opera", (".config/opera", "snap/opera/current/.config/opera"), "chromium"),
    "chromium": (
        "Chromium",
        (".config/chromium", "snap/chromium/common/chromium", ".var/app/org.chromium.Chromium/config/chromium"),
        "chromium",
    ),
}  # fmt: skip
# On Windows: the folder in the user's local (or roaming) application data. Chrome
# and Edge seal their cookies for themselves alone, so they are not here.
SOURCES_WINDOWS = {
    "brave": ("Brave", "LOCALAPPDATA", "BraveSoftware/Brave-Browser/User Data"),
    "vivaldi": ("Vivaldi", "LOCALAPPDATA", "Vivaldi/User Data"),
    "opera": ("Opera", "APPDATA", "Opera Software/Opera Stable"),
    "chromium": ("Chromium", "LOCALAPPDATA", "Chromium/User Data"),
}
MAX_SITES = 300
WINDOWS = sys.platform == "win32"
LINUX = sys.platform == "linux"
_EPOCH = 11_644_473_600  # Chromium counts from 1601
_SAME_SITE = {0: "None", 1: "Lax", 2: "Strict"}
_SECOND = {"co", "com", "org", "net", "gov", "edu", "ac", "or", "ne", "go", "idv"}


class SignInError(RuntimeError):
    pass


def support() -> Path:
    return Path.home() / "Library" / "Application Support"


def _places() -> list[tuple[str, str, Path, str]]:
    """(id, name, folder, name of its key) of every browser that could be here."""
    if LINUX:
        return [
            (key if i == 0 else f"{key}-{i}", name, Path.home() / folder, service)
            for key, (name, folders, service) in SOURCES_LINUX.items()
            for i, folder in enumerate(folders)
        ]
    if WINDOWS:
        return [
            (key, name, base / folder, str(base / folder))
            for key, (name, where, folder) in SOURCES_WINDOWS.items()
            if (base := Path(os.environ.get(where) or "/nonexistent"))
        ]
    return [(key, name, support() / folder, service) for key, (name, folder, service) in SOURCES.items()]


def site(host: str) -> str:
    """mail.google.com -> google.com, www.shop.com.tw -> shop.com.tw"""
    parts = host.lstrip(".").lower().split(".")
    keep = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in _SECOND else 2
    return ".".join(parts[-keep:])


def _stores(base: Path) -> list[tuple[str, Path]]:
    """(profile folder, cookie file) of each profile."""
    out = []
    for folder in [base, *sorted(p for p in base.glob("*") if p.name == "Default" or p.name.startswith("Profile "))]:
        for file in (folder / "Network" / "Cookies", folder / "Cookies"):
            if file.is_file():
                out.append((folder.name if folder != base else "", file))
                break
    return out


def _profile_name(base: Path, folder: str) -> str:
    try:
        state = json.loads((base / "Local State").read_text(encoding="utf-8"))
        return str(state["profile"]["info_cache"][folder]["name"])[:60]
    except (OSError, ValueError, KeyError, TypeError):
        return folder


def sources() -> list[dict]:
    out = []
    for key, name, base, _ in _places():
        stores = _stores(base)
        for profile, _file in stores:
            label = f"{name} ({_profile_name(base, profile)})" if len(stores) > 1 else name
            out.append({"id": f"{key}/{profile}", "name": label})
    return out


def _find(source: str) -> tuple[Path, str]:
    key, _, profile = source.partition("/")
    for one, _, base, service in _places():
        for folder, file in _stores(base) if one == key else ():
            if folder == profile:
                return file, service
    raise SignInError("That browser was not found on this Mac.")


def _rows(file: Path, query: str) -> tuple[list[tuple], int]:
    """From a private copy: the browser may be writing to its own file."""
    with tempfile.TemporaryDirectory(prefix="colleo-") as tmp:
        copy = Path(tmp) / "c"
        try:
            for end in ("", "-wal", "-journal"):
                if (part := file.with_name(file.name + end)).is_file():
                    shutil.copyfile(part, copy.with_name("c" + end))
            with closing(sqlite3.connect(copy)) as db:
                version = int(dict(db.execute("select key, value from meta")).get("version") or 0)
                return db.execute(query).fetchall(), version
        except (OSError, sqlite3.Error) as exc:
            raise SignInError("The sign-ins of that browser could not be read.") from exc


def sites(source: str) -> list[dict]:
    """Websites that keep something like a sign-in, last used first."""
    file, _ = _find(source)
    rows, _ = _rows(file, "select host_key, max(last_access_utc) from cookies where is_httponly = 1 group by host_key")
    last: dict[str, int] = {}
    for host, used in rows:
        name = site(str(host))
        if re.fullmatch(r"[a-z0-9.-]+\.[a-z0-9-]{2,}", name):
            last[name] = max(last.get(name, 0), int(used or 0))
    return [{"site": s} for s in sorted(last, key=last.get, reverse=True)[:MAX_SITES]]


def _key(service: str) -> bytes:
    """macOS shows its own question here, naming the key."""
    if WINDOWS:  # beside the profiles, sealed for this user
        try:
            state = json.loads((Path(service) / "Local State").read_text(encoding="utf-8"))
            sealed = base64.b64decode(state["os_crypt"]["encrypted_key"]).removeprefix(b"DPAPI")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SignInError("The sign-ins of that browser could not be read.") from exc
        if not (key := windows.unseal(sealed)):
            raise SignInError("The sign-ins of that browser could not be read.")
        return key
    if LINUX:
        return _derive(_from_keyring(service))
    p = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-w", "-s", f"{service} Safe Storage"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
    )
    if p.returncode != 0 or not p.stdout.strip():
        raise SignInError("macOS did not hand over the key of that browser, so nothing was copied.")
    return hashlib.pbkdf2_hmac("sha1", p.stdout.strip(), b"saltysalt", 1003, 16)


def _derive(secret: bytes) -> bytes:
    """As Chromium does it on Linux."""
    return hashlib.pbkdf2_hmac("sha1", secret, b"saltysalt", 1, 16)


_KEYRING = """
import sys, gi
gi.require_version("Secret", "1")
from gi.repository import Secret
schema = Secret.Schema.new("chrome_libsecret_os_crypt_password_v2", Secret.SchemaFlags.DONT_MATCH_NAME,
                           {"application": Secret.SchemaAttributeType.STRING})
sys.stdout.write(Secret.password_lookup_sync(schema, {"application": sys.argv[1]}, None) or "")
"""


def _from_keyring(service: str) -> bytes:
    """GNOME asks for the password itself when the keyring is locked. Without a
    key there, what is sealed with it stays closed."""
    try:
        p = subprocess.run(
            ["/usr/bin/python3", "-I", "-c", _KEYRING, service],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SignInError("The keyring did not hand over the key of that browser, so nothing was copied.") from exc
    if p.returncode != 0:
        raise SignInError("The keyring did not hand over the key of that browser, so nothing was copied.")
    return p.stdout.strip()


def _open(value: bytes, key: bytes, host: str, version: int) -> str | None:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    if WINDOWS:
        return _open_windows(value, key, host, version)
    if LINUX and value[:3] == b"v10":
        key = _derive(b"peanuts")  # sealed for a computer without a keyring
    elif value[:3] != (b"v11" if LINUX else b"v10"):
        return None
    try:
        d = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
        unpad = PKCS7(128).unpadder()
        plain = unpad.update(d.update(value[3:]) + d.finalize()) + unpad.finalize()
        if version >= 24:  # begins with a digest of the host it belongs to
            if plain[:32] != hashlib.sha256(host.encode()).digest():
                return None
            plain = plain[32:]
        return plain.decode()
    except (ValueError, UnicodeDecodeError):
        return None


def _open_windows(value: bytes, key: bytes, host: str, version: int) -> str | None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if value[:3] != b"v10":  # v20 is for that browser alone
        return None
    try:
        plain = AESGCM(key).decrypt(value[3:15], value[15:], None)
    except (InvalidTag, ValueError):
        return None
    if version >= 24:
        if plain[:32] != hashlib.sha256(host.encode()).digest():
            return None
        plain = plain[32:]
    return plain.decode("utf-8", "replace")


def read(source: str, wanted: list[str], key=None) -> list[dict]:
    file, service = _find(source)
    picked = set(wanted)
    rows, version = _rows(
        file,
        "select host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly, samesite, "
        "has_expires from cookies where top_frame_site_key = ''",
    )
    rows = [r for r in rows if site(str(r[0])) in picked]
    if not rows:
        return []
    key = key or _key(service)
    out = []
    for host, name, value, sealed, path, expires, secure, http_only, same, has_end in rows:
        text = value or _open(bytes(sealed), key, host, version)
        if text is None:
            continue
        c = {"name": name, "value": text, "path": path, "secure": bool(secure), "httpOnly": bool(http_only)}
        if host.startswith("."):
            c["domain"] = host
        else:  # for this host only
            c["url"] = f"{'https' if secure else 'http'}://{host}{path}"
        if has_end and expires:
            c["expires"] = expires / 1_000_000 - _EPOCH
        if same in _SAME_SITE and (same != 0 or secure):
            c["sameSite"] = _SAME_SITE[same]
        out.append(c)
    return out


async def copy(source: str, wanted: list[str], engine: Engine | None = None, key=None) -> list[str]:
    """The websites that were copied."""
    cookies = await asyncio.to_thread(read, source, wanted, key)
    if not cookies or not await bridge.put(engine or Engine(), cookies):
        raise SignInError("Nothing could be copied. Sign in to the website in Colleo's browser instead.")
    return sorted({site(c.get("domain") or c["url"].split("/")[2]) for c in cookies})


async def clear(engine: Engine | None = None) -> None:
    """Forget every sign-in in Colleo's own browser."""
    root = (engine or Engine()).root
    for core in (CHROMIUM, WEBKIT):
        await asyncio.to_thread(Engine(root, core).stop_now)
    for folder in ("ardia", "profile"):
        await asyncio.to_thread(shutil.rmtree, root / folder, True)
    (root / bridge.SESSION).unlink(missing_ok=True)
    await asyncio.to_thread(Engine(root, WEBKIT).forget_webkit)
