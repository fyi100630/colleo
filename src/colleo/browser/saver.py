"""How the browser saves memory and battery, by the rules Ardia uses.

Memory: Ardia's memory saver in its "balanced" setting (tab_lifecycle.rs and
memory_pressure.rs in github.com/ardia-browser/ardia): how many tabs stay
awake follows the computer's memory, and the longest unused ones beyond that
sleep after 20 minutes, sooner when memory gets short. Battery: its saver goes
on in Low Power Mode and on a low battery. Here nobody looks at the tabs, so
pages also stop working as soon as no helper needs them.
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass

from . import linux, windows

GIB = 1 << 30
MINUTE = 60.0
NORMAL, WARNING, CRITICAL = 1, 2, 4  # as macOS counts memory pressure
FLOOR, CEILING, PER_GIB = 6, 14, 0.5  # tabs that may stay awake
UNUSED_S = {NORMAL: 20 * MINUTE, WARNING: 5 * MINUTE, CRITICAL: 2 * MINUTE}
LOW_BATTERY = 20  # percent
TICK_S = 15


@dataclass(frozen=True)
class System:
    memory: int = 8 * GIB
    pressure: int = NORMAL
    on_battery: bool = False
    percent: int = 100
    low_power: bool = False

    @property
    def saving(self) -> bool:
        return self.low_power or (self.on_battery and self.percent <= LOW_BATTERY)

    @property
    def quiet_s(self) -> float:
        """Unused for this long, pages stop working."""
        return 5 if self.saving else 30

    @property
    def close_s(self) -> float:
        """Unused for this long, the whole browser closes."""
        return 2 * MINUTE if self.saving or self.pressure != NORMAL else 10 * MINUTE

    @property
    def awake(self) -> int:
        if self.pressure != NORMAL:
            return FLOOR
        return min(CEILING, max(FLOOR, round(self.memory / GIB * PER_GIB)))


def _run(*argv: str) -> str:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def system() -> System:
    if sys.platform == "linux":
        size, short = linux.memory()
        on, percent, low = linux.power()
        return System(size, {"critical": CRITICAL, "warning": WARNING}.get(short, NORMAL), on, percent, low)
    if sys.platform == "win32":
        size, short = windows.memory()
        on, percent, low = windows.power()
        return System(size, {"critical": CRITICAL, "warning": WARNING}.get(short, NORMAL), on, percent, low)
    if sys.platform != "darwin":
        return System()
    sizes = _run("/usr/sbin/sysctl", "-n", "hw.memsize", "kern.memorystatus_vm_pressure_level").split()
    memory, pressure = (
        (int(x) for x in sizes) if len(sizes) == 2 and all(x.isdigit() for x in sizes) else (8 * GIB, NORMAL)
    )
    batt, power = _run("/usr/bin/pmset", "-g", "batt"), _run("/usr/bin/pmset", "-g")
    percent = re.search(r"(\d+)%", batt)
    return System(
        memory=memory,
        pressure=pressure if pressure in UNUSED_S else NORMAL,
        on_battery="'Battery Power'" in batt,
        percent=int(percent[1]) if percent else 100,
        low_power=bool(re.search(r"^\s*lowpowermode\s+1\b", power, re.M)),
    )


def to_sleep(used: dict[str, float], tabs: dict[str, int], now: float, s: System) -> list[str]:
    """The helpers whose tabs should sleep, longest unused first. `used`: when
    each last did something; `tabs`: how many awake tabs each has."""
    out, awake = [], sum(tabs.values())
    for who in sorted(tabs, key=lambda w: used.get(w, 0)):
        if awake <= s.awake:
            break
        if now - used.get(who, 0) >= UNUSED_S[s.pressure]:
            out.append(who)
            awake -= tabs[who]
    return out
