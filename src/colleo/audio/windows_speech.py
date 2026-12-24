"""Windows' own speech recognition, as the Mac has Apple Speech: part of the
system, so there is nothing to download, and nothing leaves the computer.

It hears the languages whose speech part is installed (Settings > Time &
language > Language). It is asked through Windows PowerShell, which every
Windows has; the recording goes through a file that is deleted at once.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

SPEC = "windows"
LIMIT_S = 60
_RUN = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName System.Speech
$all = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers())
"""
_LIST = _RUN + "ConvertTo-Json -Compress @($all | ForEach-Object { $_.Culture.Name })\n"
_HEAR = (
    _RUN
    + r"""
$want = @($env:COLLEO_SPEECH_WANT -split ',') + (Get-Culture).Name + 'en'
$pick = $null
foreach ($w in $want) {
  if (-not $w) { continue }
  $pick = $all | Where-Object { $_.Culture.Name -eq $w } | Select-Object -First 1
  if (-not $pick) { $pick = $all | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq ($w -split '-')[0] } | Select-Object -First 1 }
  if ($pick) { break }
}
if (-not $pick) { $pick = $all[0] }
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine $pick
$engine.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$engine.SetInputToWaveFile($env:COLLEO_SPEECH_FILE)
$said = @()
while ($true) {
  try { $r = $engine.Recognize() } catch [InvalidOperationException] { break }
  if ($null -eq $r) { break }
  $said += $r.Text
}
$engine.Dispose()
ConvertTo-Json -Compress @($said)
"""
)
_languages: list[str] | None = None


def _ask(script: str, **more: str) -> list[str]:
    """OSError when Windows did not answer with a list."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    exe = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    try:
        r = subprocess.run(
            [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=LIMIT_S, env=os.environ | more,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        said = json.loads(r.stdout.decode("utf-8", "replace").strip() or "null") if r.returncode == 0 else None
    except (subprocess.SubprocessError, ValueError) as exc:
        raise OSError(f"Windows' speech recognition did not answer ({type(exc).__name__})") from None
    if isinstance(said, str):  # PowerShell writes a list of one as the one
        said = [said]
    if not isinstance(said, list):
        raise OSError("Windows' speech recognition did not work here")
    return [str(x) for x in said]


def languages() -> list[str]:
    """What it can hear, as en-US, zh-TW; [] without any."""
    global _languages
    if sys.platform != "win32":
        return []
    if not _languages:  # a language can be added while Colleo runs
        try:
            _languages = _ask(_LIST)
        except OSError:
            return []
    return _languages


def hear(pcm: bytes, rate: int, wanted: list[str]) -> str:
    """The words in 16-bit mono sound."""
    if len(pcm) < rate // 5:  # a tenth of a second
        return ""
    fd, name = tempfile.mkstemp(suffix=".wav", prefix="colleo-")
    os.close(fd)
    try:
        with wave.open(name, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(rate)
            f.writeframes(pcm[: len(pcm) // 2 * 2])
        want = ",".join(w for w in wanted if w and all(c.isalnum() or c == "-" for c in w))
        said = _ask(_HEAR, COLLEO_SPEECH_FILE=name, COLLEO_SPEECH_WANT=want)
    finally:
        Path(name).unlink(missing_ok=True)
    east = any("\u3040" <= c <= "\u9fff" for c in "".join(said))  # no spaces between those
    return ("" if east else " ").join(x.strip() for x in said if x.strip())
