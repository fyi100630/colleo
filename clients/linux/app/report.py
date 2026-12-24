"""The text for a GitHub issue (app/Sources/ColleoCore/DiagnosticReport.swift): versions, settings
and the brain's own error lines. No keys, no request text, nothing seen on screen."""

import re
from pathlib import Path

LINES, WIDTH = 200, 300
PREFIXES = (
    "brain listening", "colleo ", "provider ", "push to talk:", "refused ", "Could not ", "WARNING", "ERROR",
    "error:", "warning:",
)  # fmt: skip


def quotes_out(line):
    """Quoted text blanked, and an unclosed quote to the end of the line: it can be what was typed."""
    line = re.sub(r'"(?:[^"\\]|\\.?)*(?:"|$)', '"…"', line)
    line = re.sub(r"“[^”]*(?:”|$)", "“…”", line)
    return re.sub(r"(^|[\s(\[=:])'(?:[^'\\]|\\.?)*(?:'|$)", r"\1'…'", line)


def scrub(line, secrets, home):
    for s in sorted(filter(None, secrets), key=len, reverse=True):
        line = line.replace(s, "…")
    if home not in ("", "/"):
        line = line.replace(home, "~")
    if not line.strip().startswith('File "'):  # a traceback keeps its paths
        line = quotes_out(line)
    return line if len(line) <= WIDTH else line[: WIDTH - 1] + "…"


def allowed(line):
    """The line to keep, maybe shortened; None leaves it out. A task's words are the model's: only its state stays."""
    if m := re.fullmatch(r"task (\S+) (\w+)(?:: (.*))?", line):
        head = f"task {m[1]} {m[2]}"
        first = (m[3] or "").split(": ")[0].strip()
        return head if m[2] == "done" or not first else f"{head}: {first}"
    if line.startswith(PREFIXES) or re.match(r"[A-Za-z_][\w.]*(Error|Exception|Warning|Exit|Interrupt)\b", line):
        return line
    return None


def safe_lines(text, secrets, home):
    kept, left, inside = [], 0, False
    for line in filter(None, text.splitlines()):
        if line.startswith("Traceback (most recent call last)"):
            inside = True
            kept.append(line)
        elif inside:
            inside = line.startswith((" ", "\t"))
            kept.append(scrub(line, secrets, home))
        elif safe := allowed(line):
            kept.append(scrub(safe, secrets, home))
        else:
            left += 1
    return kept[-LINES:], left + max(0, len(kept) - LINES)


def make(facts, task, problem, logs, secrets, home=None):
    """`facts`: [(name, value)]; `logs`: [(file name, text)], the current one first."""
    home = str(Path.home()) if home is None else home
    out = ["Colleo report (no keys, no request text, no screen content)", ""]
    out += [f"{name}: {scrub(str(value), secrets, home)}" for name, value in facts]
    if task:
        out.append("Last task: {}, {} mode, {} steps, {:.1f} s".format(*task))
    if problem:
        out.append("Last problem: " + scrub(problem, secrets, home))
    for name, text in logs:
        lines, left = safe_lines(text, secrets, home)
        out += ["", f"--- {name}: {len(lines)} lines kept, {left} left out ---", *lines]
    return "\n".join(out) + "\n"
