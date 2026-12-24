#!/usr/bin/env python3
"""Stands in for wsl.exe in tests/test_rooms_wsl.py: the same words, with a
folder and a mount namespace where WSL has a disk and a machine. As root, on Linux."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ["FAKE_WSL"])
MOUNTS = """set -e
new=$1; shift
mount --bind "$new" "$new"; cd "$new"
mount -t proc none proc; mount --rbind /sys sys; mount --rbind /dev dev; mount -t tmpfs none run; mount -t tmpfs none tmp
cp /etc/resolv.conf etc/resolv.conf 2>/dev/null || true
mkdir -p mnt/old; pivot_root . mnt/old; cd /; umount -l /mnt/old
exec "$@"
"""


def main() -> int:
    a = sys.argv[1:]
    if a[:1] in (["--status"], ["--terminate"]):
        return 0
    if a[:2] == ["--list", "--quiet"]:
        names = [p.name for p in ROOT.iterdir()]
        print("\n".join(names))
        return 0 if names else 1
    if a[:1] == ["--import"]:
        to = ROOT / a[1]
        to.mkdir()
        return subprocess.run(["/usr/bin/tar", "-xpf", a[3], "-C", str(to), "--numeric-owner"]).returncode
    if a[:1] == ["--unregister"]:
        shutil.rmtree(ROOT / a[1])
        return 0
    if a[0] == "-d" and a[2:5] == ["-u", "root", "--exec"]:
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"}
        env |= {
            k: v for k, v in os.environ.items() if k.lower().endswith("_proxy") or k in ("SSL_CERT_FILE", "EXTRA_CA")
        }
        argv = ["unshare", "-m", "--propagation", "private", "sh", "-c", MOUNTS, "sh", str(ROOT / a[1]), *a[5:]]
        os.execvpe(argv[0], argv, env)
    print("Invalid command line", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
