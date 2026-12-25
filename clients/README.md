# Colleo clients for Windows and Linux

Rust workspace: `core` (shared, OS-neutral), `windows`, `linux`. The macOS
client is the Swift package in `app/` (moving to `clients/macos/`). Layout,
technology choice and first tasks: `MONOREPO.md`.

```
make test-clients       # every Rust test, plus end-to-end runs against the real brain with the fake model
make test-windows       # Windows crate only
make check-windows      # type-check the real Windows backends from any OS (needs the msvc target in rustup)
make test-linux         # Linux crate only
make check-linux        # type-check the Linux backends for x86_64 Linux from any OS (rustup target)
make e2e-linux          # Linux only: real backends against Xvfb, at-spi2-core and GTK windows
make appimage-linux     # Linux x86_64 only: AppImage with the bundled brain (never published)
make deb-linux          # Ubuntu x86_64 only: deb with the same content, an app menu entry and a window (never published)
make build-clients      # release binaries
```

The Windows client's real backends, its fixture app, end-to-end test and MSI
packaging: `windows/README.md`.

Every test runs on any OS: the OS seams (`core/src/backend.rs`: capture,
accessibility, input, process identity) have fakes (`core/src/fakes.rs`) that
never capture the real screen or touch the real pointer or keyboard. The
end-to-end tests start the brain with the scripted fake model
(`scripts/fake_brain.py`, loopback only, no key) when `COLLEO_PYTHON` points
at a Python with the brain installed; `make test-clients` sets it.

Try a client against a local brain, with the fakes:

```
cargo run --manifest-path clients/Cargo.toml -p colleo-linux -- --fake --text "show me a dry run"
```

Modes: dry-run (the default), background (needs `--private`: it acts only on
the bound app), guide (explain, point and draw; the client refuses every
acting command itself) and drive (needs the app's consent flow, so the
headless binaries refuse it).

## Linux client

```
colleo-linux [--brain URL] [--text TEXT] [--mode dry-run|background|guide] [--private NAME|pid:N]
               [--max-width N]
```

Screenshots are scaled down by a whole factor to at most 1920 px wide.
`--max-width N` (320 to 7680) sets another cap. A vision model on this
computer (Ollama, LM Studio, vLLM) can take over a minute to read a 1920 px
screenshot on a small GPU or the CPU; `--max-width 1280` sends 960 px on a
1920-wide screen and answers much sooner (public #1225). The brain gives a
model server on this computer up to 300 s per read, and a timeout with one
names this flag.

| Part | X11 | Wayland |
|---|---|---|
| Full screen (default) | root window, RandR monitors | ScreenCast portal, monitor source, PipeWire (`pipewire` feature) |
| Private mode (fail closed) | the target's own window pixmaps (Composite) on a black frame; windows by `_NET_WM_PID` plus /proc start time; a window shows only after Damage reports the app redrew all of it since its pixmap was made (first redirect, map, resize) | ScreenCast portal, window source (the compositor streams that one window) |
| Accessibility (Private mode only) | AT-SPI over zbus, only connections whose pid (and start time) is the target, checked again for every bus name met while walking; password text never read; full-screen runs ask the app in front only where its password fields are, to black them out | same |
| Background mode | AT-SPI Action (a press-like action only, never "action 0"), EditableText, Component.GrabFocus; pointer and keyboard untouched; coordinate input refused | same |
| Background mode in the app (`own_screen`) | looks at the user's screen; what it opens runs on a hidden X server (Xvfb) with a session bus, runtime folder and cookie of its own (`own.rs`), where XTest is real input; the two pictures never share coordinates (`both.rs`); snaps can not run there | same, the user's screen by the ScreenCast portal |
| Drive mode | XTest (refused while the user holds a modifier) | RemoteDesktop portal |
| Esc twice | XInput2 raw events; XTest input is tagged as the agent's | GlobalShortcuts portal stop shortcut (default Ctrl+Shift+Esc; GNOME keeps Super+Esc for itself), stops everything at once; counts only when the compositor reports the keys it bound |

Background mode needs a working stop monitor: without one (no XInput2, or a
stop shortcut the compositor did not bind) only dry-run and guide run.
Portal calls time out (10 s for a call, 120 s for a dialog answer).
After the Wayland portal opens the stream, Colleo waits up to 5 seconds
for the first usable PipeWire frame. If the portal omits the stream size
or reports an empty size, Colleo uses the frame dimensions.
The capture links only to the portal's own stream: by its `pipewire-serial`
(ScreenCast v6), or, from an older portal, by the node id that session
returned, and only when the portal's PipeWire remote lists that node. If it
does not, capture is refused; it never falls back to another node, such as
a camera.
Frames come as 32-bit RGB in shared memory or, for compositors that share
only DMA-BUFs and require a modifier (niri), as linear DMA-BUFs, which the
CPU reads directly. Tiled DMA-BUF layouts are not offered. If the compositor
and Colleo find no format in common, PipeWire's error ("no more input
formats") stops capture at once instead of after the 5 seconds.

`--private NAME` matches /proc comm, the executable name, X11 WM_CLASS or the
AT-SPI application name; two running instances are refused (use `pid:N`).
The client sends `platform: "linux"` in session.create (the core derives it
from the client name).

What has run where:

- macOS: every pure part (pixels and JPEG, window ownership, paint tracking,
  the AT-SPI walk over a scripted bus, key maps, XInput2 mapping, portal
  parsing, target resolution, the stop-monitor rule) is unit-tested;
  `make check-linux` type-checks and clippy-checks all Linux code except the
  `pipewire` module.
- Real Linux (Ubuntu 24.04, Xvfb, throwaway machine): `scripts/e2e.sh`
  passes; the AppImage script has run there (see the PR). The Wayland
  portals have run on Ubuntu 26.10 with GNOME 51 (see the Ubuntu package).
- Wayland Private mode: the portal does not say which process owns the
  window the user picked, so the binding is the user's pick in the dialog.

The AppImage script remaps build paths in the binary (`--remap-path-prefix`),
drops pip's `direct_url.json`, and fails if the home or repo path appears in
the client, the brain or its metadata.

The Ubuntu package (`packaging/build-deb.sh`) is the AppImage's AppDir in
`/usr/lib/colleo`, `colleo` and `colleo-app` in `/usr/bin`, and
`ai.colleo.app.desktop`, which GNOME's portal wants installed before it binds
the Wayland stop shortcut. `colleo-app` is the Mac app's interface for Ubuntu
(`linux/app`): the bar at the top, the companion, the dialogue, plans and
drawings, settings, history and the team window. It runs on the
distribution's Python with GTK 3 and WebKitGTK; `linux/app/core.py` holds what
it does and imports neither, so `tests/test_linux_app.py` covers it on any
computer. It starts AppRun's `brain` with its own port and owner token and
`colleo-linux app`, which speaks JSON lines (`core/src/app.rs`). Both end when
their stdin closes, so with the app, however that ends. Consent is a card
naming who receives data; the app never accepts for the user. Keys are in the
login keyring. `make linux-app` runs it from a checkout and needs:

    sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
      gir1.2-soup-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-secret-1 gir1.2-atspi-2.0 qrencode \
      pulseaudio-utils speech-dispatcher x11-utils bubblewrap libpipewire-0.3-dev clang

- Its windows go through X11 (XWayland on Wayland): Wayland gives no app a
  place on the screen or a window above the others.
- Sandboxes (`src/colleo/rooms/podman.py`) speak the protocol of the Mac's
  `colleo-room` and keep each room in a rootless Podman container, in a store
  of Colleo's own: no network card, no folder of the computer, root inside is
  nobody outside. The way out is a listener in the room's network that leads to
  Colleo's door. Memory and the number of programs are limited through the
  user's systemd, cores by affinity; the disk is measured once a minute, and
  what writes over its size is ended. No virtual machines.
- GNOME before 48 lets no app bind a shortcut, so the app offers to add
  Ctrl+Shift+Esc (`colleo-app --stop`) to the user's own keyboard shortcuts.
  Without a stop key Colleo only plans and points.
- Ubuntu 22.04 needs care in four more places. PipeWire 0.3 links a stream by
  `node.target`. Its portal lends no clipboard, so text no key has is pasted
  through XWayland's (`xclip.rs`). `GetActions` ends a GTK 3 app there, so
  Colleo asks for each name. GNOME 42 forgets with every picture where a window
  takes clicks, so `Floating.shape` says it again each time; while Colleo's bar
  moves, a click beside it can still be lost now and then.
- Colleagues and chores run in bubblewrap plus Landlock
  (`src/colleo/team/lock_linux.py`) and need Linux 6.12; Ubuntu 24.04 gets it
  with `linux-generic-hwe-24.04`, 22.04 not at all. Without it they do not start, and say why.
- An app shows its controls and password fields only while something listens
  to the accessibility bus. Chrome and Electron ask once, when they start: one
  that was open before Colleo stays unseen until it is opened again, and
  Colleo says so. Starting Colleo at login avoids it.
- On Wayland the desktop asks for the screen each time a session starts. Drive
  and Takeover also need "Allow Remote Interaction" in that dialog.
- A Drive task minimizes Colleo's ordinary windows, since it may not click on
  them and Wayland does not say what is behind them.
- What has run where, with a scripted model: Dry run, Guide, Background, Drive
  with Chinese text, the stop key and the Sandboxes page on Ubuntu 22.04
  (GNOME 42), 24.04 (GNOME 46), 26.04 (GNOME 50) and 26.10 (GNOME 51), all on
  Wayland; all but the Sandboxes page also on 22.04 and 24.04 under X11.
  Everything above on Ubuntu 26.10
  (GNOME 51 on Wayland, software rendering, one virtual display at 100, 125
  and 200 %) with GTK 3, GTK 4 and Chrome windows, native and through XWayland,
  and with a Chinese input method on; and under Xvfb with openbox on Ubuntu
  24.04. Not tried: real models and accounts, a microphone, a phone, several
  displays, a graphics card, and the AppArmor profile
  (`packaging/deb/colleo-lock`, parsed but never loaded).

Hosted services (public #1250): the brain the AppImage or the Windows client
starts by itself keeps the shell's keys but runs with `serve
--only-named-hosted`, so the safety check and speech-to-text use a hosted
model only when you named one (`decider` / `stt` in the config file,
`COLLEO_DECIDER` / `COLLEO_STT`, `--decider` / `--stt`). Both
clients print at the start of every run which hosted services the brain sends
the screen, text or audio to, from its `session.created`; a job an older brain
does not report is printed as "an unknown service". `Colleo.AppImage brain`
and `colleo-brain.cmd` run by hand do not add the flag.

Consent before the first frame: a run without `--text` connects, prints
"connected, no screen sent" and exits. It sends no frame, and the client
builds no screen or input backend for it (on Wayland no screen-share dialog).
A real run with `--text` names those hosted services, and the brain itself
when `--brain` is on another machine, then waits for Enter before its first
frame (`--yes` accepts without asking; no terminal and no `--yes` sends no
frame). What is shared and how to stop is printed after the yes. The yes is
kept per recipient in `~/.colleo/client-consent.json`
(`%USERPROFILE%\.colleo` on Windows), and a run that names a service not
accepted yet asks again, as the Mac app's disclosure does. `--fake` runs send
the fixture frame and do not ask.

Owner proof: a launcher that starts the brain (AppRun, `colleo.cmd`, the
Windows client's own start) gives it a fresh 32-byte token in
`COLLEO_OWNER_TOKEN`, and the client the same token with
`COLLEO_OWNER_BRAIN` naming that brain's URL. The client proves the token
with HMAC-SHA256 over a fresh nonce in `session.create` and stops with "brain
not verified" before any frame unless the brain proves it back in
`session.created` (the Mac app's handshake, `core/src/owner.rs`). A brain the
launch did not start is used but named: "brain not verified: this launch did
not start the brain". The Windows client starts its brain on the next free
port when another program (not a Colleo brain) holds the asked one.
`COLLEO_OWNER_BRAIN` names the brain the token is for, so a token in the
environment is never offered to a brain at another address. Until the proof
matches, the client acts on nothing the brain sends. A brain started with a
token serves only the Colleo that started it, so a second launch while it
runs (a second AppImage, Start menu entry or terminal run) is refused: the
client says another Colleo is running and to close it first, and exits 3.

Dependencies are pinned exactly in `Cargo.toml` and fixed with checksums in
`Cargo.lock`; build with `--locked`. Add one only pinned, with a reason.
Linux: `x11rb` 0.13.2, `zbus` 5.13.2 (pure Rust), `jpeg-encoder` 0.6.1 (pure
Rust, all OSes), `pipewire` 0.9.2 (optional, needs libpipewire-0.3 and clang).
