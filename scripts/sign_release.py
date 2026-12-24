#!/usr/bin/env python3
"""Make the files of a Mac release from dist/Colleo.dmg, signed with the update key.

    python3 scripts/sign_release.py            dist/release/ (for GitHub) and dist/download/ (for the website)
    python3 scripts/sign_release.py --deb F    the signed manifest for the Ubuntu package F, into dist/release/
    python3 scripts/sign_release.py --new-key  once: make the update key

The private half of the key is only in this Mac's keychain ("Colleo update
key"), never in the repo or on GitHub. Its public half is in
src/colleo/update_keys.json and ships in every build. Whoever loses the
private half can no longer send updates to installed copies: keep a backup.
"""

from __future__ import annotations

import base64
import datetime
import hashlib
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from colleo import update  # noqa: E402

ITEM = ["-a", "colleo", "-s", "Colleo update key"]


def private_key() -> Ed25519PrivateKey | None:
    r = subprocess.run(["security", "find-generic-password", *ITEM, "-w"], capture_output=True, text=True)
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(r.stdout)) if r.returncode == 0 else None


def new_key() -> None:
    if private_key() or update.load_keys():
        raise SystemExit("There is an update key already. A second one would lock installed copies out.")
    key = Ed25519PrivateKey.generate()
    secret = base64.b64encode(key.private_bytes_raw()).decode()
    # Through standard input, so the secret is never in a process list.
    subprocess.run(
        ["security", "-i"],
        input=f'add-generic-password -a colleo -s "Colleo update key" -w {secret}\n',
        text=True,
        check=True,
        capture_output=True,
    )
    if private_key() is None:
        raise SystemExit("The keychain did not keep the key.")
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    update.KEYS_FILE.write_text(
        json.dumps(
            {"schema": 1, "keys": [{"id": datetime.date.today().strftime("%Y-%m"), "ed25519": public}]}, indent=2
        )
        + "\n"
    )
    print("made; the public half is in", update.KEYS_FILE.relative_to(ROOT))


def release() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    dmg, key = ROOT / "dist/Colleo.dmg", private_key()
    if key is None:
        raise SystemExit("The update key is not in this keychain.")
    data = dmg.read_bytes()
    digest, today = hashlib.sha256(data).hexdigest(), datetime.date.today().isoformat()
    team = subprocess.run(["codesign", "-dv", str(dmg)], capture_output=True, text=True).stderr
    team = next((x.split("=", 1)[1] for x in team.splitlines() if x.startswith("TeamIdentifier=")), "not set")
    manifest = json.dumps(
        {
            "schema": 1,
            "version": version,
            "tag": f"v{version}",
            "published": today,
            "notes_url": f"https://github.com/{update.FEED_REPO}/releases/tag/v{version}",
            "assets": {
                "macos-arm64": {
                    "name": "Colleo-macOS.dmg",
                    "sha256": digest,
                    "size": len(data),
                    "team_id": None if team == "not set" else team,
                }
            },
        },
        indent=2,
    ).encode()
    signature = base64.b64encode(key.sign(manifest)) + b"\n"
    update.verify_signature(manifest, signature, update.load_keys())  # what installed copies will do
    update.parse_manifest(manifest)
    for folder, name in (("release", "Colleo-macOS.dmg"), ("download", "Colleo.dmg")):
        out = ROOT / "dist" / folder
        out.mkdir(parents=True, exist_ok=True)
        for old in out.iterdir():  # the browser plugin's files stay in their own folder
            if old.is_file():
                old.unlink()
        shutil.copyfile(dmg, out / name)
        (out / "SHA256SUMS").write_text(f"{digest}  {name}\n")
    (ROOT / "dist/release" / update.MANIFEST_NAME).write_bytes(manifest)
    (ROOT / "dist/release" / update.SIGNATURE_NAME).write_bytes(signature)
    (ROOT / "dist/download/latest.json").write_text(
        json.dumps({"version": version, "size": len(data), "sha256": digest, "published": today})
    )
    print(f"v{version}, {len(data) / 1e6:.0f} MB, {digest}")


def release_deb(deb: Path) -> None:
    """The Ubuntu app's updates: a manifest of its own, so installed Mac copies never read it."""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    key = private_key()
    if key is None:
        raise SystemExit("The update key is not in this keychain.")
    data = deb.read_bytes()
    manifest = json.dumps(
        {
            "schema": 1,
            "version": version,
            "tag": f"v{version}",
            "published": datetime.date.today().isoformat(),
            "notes_url": f"https://github.com/{update.FEED_REPO}/releases/tag/v{version}",
            "assets": {
                "ubuntu-amd64": {
                    "name": "Colleo-ubuntu-amd64.deb",
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size": len(data),
                }
            },
        },
        indent=2,
    ).encode()
    signature = base64.b64encode(key.sign(manifest)) + b"\n"
    update.verify_signature(manifest, signature, update.load_keys())
    update.parse_manifest(manifest)
    out = ROOT / "dist/release"
    out.mkdir(parents=True, exist_ok=True)
    (out / update.DEB_MANIFEST_NAME).write_bytes(manifest)
    (out / (update.DEB_MANIFEST_NAME + ".sig")).write_bytes(signature)
    print(f"v{version}, {len(data) / 1e6:.0f} MB, for the Ubuntu app")


if __name__ == "__main__":
    if "--deb" in sys.argv:
        release_deb(Path(sys.argv[sys.argv.index("--deb") + 1]))
    else:
        new_key() if "--new-key" in sys.argv else release()
