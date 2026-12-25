"""What Colleo's browser does differently on Linux, without a browser."""

import socket
import sqlite3
import sys
from types import SimpleNamespace

import pytest

from colleo.browser import engine, install, linux, saver, signins

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")


@pytest.fixture
def kit(tmp_path, monkeypatch):
    exe = tmp_path / "colleo-browse"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setenv("COLLEO_BROWSE_PROGRAM", str(exe))
    return exe


def test_the_package_brings_the_control_program(kit, tmp_path, monkeypatch):
    assert install.supported() and install.program(install.KIT, tmp_path) == kit
    assert install.to_download() == install.pin(install.ENGINE)["size"]
    assert install.ready(kit_only=True, root=tmp_path) and not install.ready(root=tmp_path)
    monkeypatch.setenv("COLLEO_BROWSE_PROGRAM", str(tmp_path / "missing"))
    assert not install.supported()


def test_the_official_browser_is_pinned_for_both_processors():
    pins = install.pins()[install.ENGINE]
    for cpu in ("x64", "arm64"):
        p = pins["files"][f"linux-{cpu}"]
        assert p["url"].endswith(f"/v{pins['version']}/Ardia-{pins['version']}-linux-{cpu}.tar.xz")
        assert len(p["sha256"]) == 64 and p["size"] > 100_000_000


def test_only_the_browser_itself_may_hold_its_port():
    import os

    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        assert linux.listens(os.getpid(), port)
        assert not linux.listens(os.getppid(), port)
    assert not linux.listens(os.getpid(), port) and not linux.listens(os.getpid(), None)


def test_a_hidden_browser_never_gets_the_users_screen(kit, tmp_path, monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    exe = install.folder(install.ENGINE, tmp_path) / "ardia/bin/ardia"
    exe.parent.mkdir(parents=True)
    exe.write_text(f'#!/bin/sh\nenv > {tmp_path}/env; echo "$@" > {tmp_path}/argv; exec sleep 30\n')
    exe.chmod(0o755)

    class Screen:
        env = {"DISPLAY": ":99", "XAUTHORITY": "x"}

        proc = SimpleNamespace(pid=2**22 + 1)  # nobody has it

        def __init__(self, root):
            pass

        def end(self):
            pass

    monkeypatch.setattr(linux, "Screen", Screen)
    e = engine.Engine(tmp_path, "chromium")
    engine.save_settings(tmp_path, port=45678)
    monkeypatch.setattr(e, "address", lambda: "ws://x")
    monkeypatch.setattr(e, "_holds_port", lambda pid: (tmp_path / "argv").is_file())
    try:
        e._start(engine.HIDDEN, [])
        said, argv = (tmp_path / "env").read_text(), (tmp_path / "argv").read_text()
        assert "DISPLAY=:99\n" in said and "WAYLAND_DISPLAY" not in said and "ARDIA_BACKGROUND=1" in said
        assert "--remote-debugging-port=45678" in argv and "--password-store=basic" in argv
        e._stop()
        (tmp_path / "argv").unlink()
        e._start(engine.SIGN_IN, [])
        while not (tmp_path / "argv").is_file():
            pass
        said, argv = (tmp_path / "env").read_text(), (tmp_path / "argv").read_text()
        assert "WAYLAND_DISPLAY=wayland-0\n" in said and "remote-debugging" not in argv
    finally:
        e._stop()


def test_the_browser_itself_is_started_where_colleo_has_leave_for_its_sandbox(tmp_path, monkeypatch):
    exe, itself = tmp_path / "ardia/bin/ardia", tmp_path / "ardia/lib/ardia/ardia"
    itself.parent.mkdir(parents=True)
    itself.touch()
    monkeypatch.setattr(linux, "PROFILE", tmp_path / "profile")
    assert linux.launch(exe, True) == [str(exe)], "no leave: the script says what is missing"
    linux.PROFILE.touch()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert linux.launch(exe, True) == [str(itself), "--ozone-platform=x11"], "never the user's screen"
    assert linux.launch(exe, False)[-1] == "--ozone-platform=wayland"
    monkeypatch.delenv("WAYLAND_DISPLAY")
    assert linux.launch(exe, False) == [str(itself), "--ozone-platform=x11"]
    assert not any("no-sandbox" in a for hidden in (True, False) for a in linux.launch(exe, hidden))


def test_the_battery_and_the_memory_are_read(tmp_path):
    for name, kind, status, percent in (("AC", "Mains", "", 0), ("BAT0", "Battery", "Discharging", 15)):
        d = tmp_path / name
        d.mkdir()
        (d / "type").write_text(kind + "\n")
        (d / "status").write_text(status + "\n")
        (d / "capacity").write_text(f"{percent}\n")
    profile = tmp_path / "profile"
    profile.write_text("low-power\n")
    assert linux.power(tmp_path, profile) == (True, 15, True)
    assert linux.power(tmp_path / "none", tmp_path / "none") == (False, 100, False)
    assert linux.memory()[0] > 1 << 28 and saver.system().pressure in saver.UNUSED_S


def test_sign_ins_come_from_the_browsers_of_this_computer(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    def seal(text, secret, mark):
        pad = PKCS7(128).padder()
        e = Cipher(algorithms.AES(signins._derive(secret)), modes.CBC(b" " * 16)).encryptor()
        return mark + e.update(pad.update(text) + pad.finalize()) + e.finalize()

    monkeypatch.setenv("HOME", str(tmp_path))
    file = tmp_path / "snap/chromium/common/chromium/Default/Cookies"
    file.parent.mkdir(parents=True)
    with sqlite3.connect(file) as db:
        db.execute("create table meta (key, value)")
        db.execute("insert into meta values ('version', '20')")
        db.execute(
            "create table cookies (host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly,"
            " samesite, has_expires, top_frame_site_key, last_access_utc)"
        )
        for name, secret, mark in (
            ("a", b"in the keyring", b"v11"),
            ("b", b"peanuts", b"v10"),
            ("c", b"other", b"v11"),
        ):
            db.execute(
                "insert into cookies values ('.shop.com', ?, '', ?, '/', 0, 1, 1, 1, 0, '', 5)",
                (name, seal(name.encode() * 3, secret, mark)),
            )
    assert [s["name"] for s in signins.sources()] == ["Chromium"]
    source = signins.sources()[0]["id"]
    assert signins.sites(source) == [{"site": "shop.com"}]
    monkeypatch.setattr(signins, "_from_keyring", lambda service: {"chromium": b"in the keyring"}[service])
    assert {c["name"]: c["value"] for c in signins.read(source, ["shop.com"])} == {"a": "aaa", "b": "bbb"}
