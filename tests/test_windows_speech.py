"""Windows' own speech recognition, with a stand-in for PowerShell."""

import sys
import wave

import pytest

from colleo.audio import local_speech, windows_speech


def test_the_recording_goes_through_a_file_that_does_not_stay(monkeypatch, tmp_path):
    monkeypatch.setattr(windows_speech.tempfile, "tempdir", str(tmp_path))
    seen = {}

    def ask(script, **more):
        with wave.open(more["COLLEO_SPEECH_FILE"]) as f:
            seen.update(rate=f.getframerate(), frames=f.getnframes(), want=more["COLLEO_SPEECH_WANT"])
        return ["open the ", " window"]

    monkeypatch.setattr(windows_speech, "_ask", ask)
    assert windows_speech.hear(bytes(48000), 24000, ["zh-TW", "", "x; rm"]) == "open the window"
    assert seen == {"rate": 24000, "frames": 24000, "want": "zh-TW"} and not list(tmp_path.iterdir())
    monkeypatch.setattr(windows_speech, "_ask", lambda *_, **__: ["打開", "視窗"])
    assert windows_speech.hear(bytes(48000), 24000, []) == "打開視窗"
    assert windows_speech.hear(bytes(100), 24000, []) == ""


def test_it_is_only_offered_on_windows_with_a_language(monkeypatch):
    if sys.platform != "win32":
        assert not local_speech.is_local("windows")
    monkeypatch.setattr(windows_speech, "languages", lambda: [])
    assert "no language it can hear" in local_speech.problem("windows")
    monkeypatch.setattr(windows_speech, "languages", lambda: ["en-US"])
    assert local_speech.problem("windows") is None
    monkeypatch.setattr(windows_speech, "hear", lambda pcm, rate, want: want[0])
    monkeypatch.setattr(local_speech, "_model", None)
    assert local_speech._run("windows", b"", 16000, "zh") == "zh"

    def fails(*_):
        raise OSError("it did not work")

    monkeypatch.setattr(windows_speech, "hear", fails)
    with pytest.raises(local_speech.LocalSpeechError, match="it did not work"):
        local_speech._run("windows", b"", 16000)


def test_the_settings_hear_of_it_also_without_the_parts_the_others_need(monkeypatch, capsys):
    from colleo import cli

    monkeypatch.setattr(cli.sys, "platform", "win32")
    monkeypatch.setattr(local_speech, "python_supported", lambda: False)
    monkeypatch.setattr(windows_speech, "languages", lambda: ["en-US"])
    assert cli.main(["speech-model", "status"]) == 0
    assert capsys.readouterr().out == "windows ready\nunavailable\n"
