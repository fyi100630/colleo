<h1 align="center"><img src="design/icon.svg" alt="" width="112"><br>Colleo</h1>

<p align="center"><b>Your computer, with colleagues.</b></p>

<p align="center">Built on <a href="https://github.com/walidboulanouar/freefall"><b>Freefall</b></a> by Walid Boulanouar and its contributors (MIT).<br>Colleo grew out of their open-source work. It is a separate project, not made or endorsed by them.</p>

<p align="center"><a href="https://colleo.ideastone.tech"><img src="docs/img/demo.png" alt="Three colleagues build a bakery website. One of them asks how it should feel and offers four choices." width="760"></a></p>

<p align="center"><a href="https://colleo.ideastone.tech"><b>Try it in your browser</b></a> (a one-minute demo with made-up jobs) · <a href="https://github.com/chengmatt416/colleo/releases/latest">Download</a></p>

Colleo is an agent for Mac, Windows and Linux (Windows and Linux in preview). It does chores in your apps, and on the Mac it gives real projects to a team of colleagues you set up. It works with any model: OpenAI, Anthropic, Google Gemini, OpenRouter or a model running on your own machine. It streams your screen and your voice, starts acting while you are still talking, and hands quick judgments to a fast decision model so the big model only plans.

## Install

Version 0.9.1 (24 Dec 2026) ships for Mac, Windows and Linux. Mac: macOS 14 or later on Apple silicon; Intel Macs are not supported ([see below](#intel-mac)). Windows and Linux are in preview: a Windows MSI (not signed yet) and a Linux AppImage are on the [releases page](https://github.com/chengmatt416/colleo/releases/latest).

One line in Terminal (checks the SHA-256 before it installs anything, no sudo):

```bash
curl -fsSL https://colleo.ideastone.tech/install.sh | sh
```

Homebrew is not published yet. Use the one-line installer or the DMG above.

From source (needs the Command Line Tools, `xcode-select --install`, no Xcode, and Python 3.11+ or [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/chengmatt416/colleo && cd colleo
make app                      # Python brain in .venv + Colleo.app, one command
open app/build/Colleo.app
```

**First open of the DMG.** Colleo is not signed with an Apple Developer ID yet, so macOS blocks the first open:

1. Drag Colleo to Applications and open it once. macOS says it cannot check it.
2. Open System Settings > Privacy & Security and click **Open Anyway** (on macOS 14 you can instead right-click the app and choose **Open**).

Once is enough. The one-line installer skips this step: it checks the download against the release's `SHA256SUMS` first and only then clears the quarantine flag on Colleo.app.

The app starts its own brain. Before you pick anything, **See it work first** on the first page runs "scroll down" as a dry run: no model, no key, no permission; nothing is captured and nothing leaves your Mac. Onboarding then asks for three permissions, lets you pick a model and paste its key (saved in your login Keychain), tells you plainly what it will send and to whom (see [What leaves your computer](#what-leaves-your-computer)), then runs a **dry run**: Colleo plans steps on your real screen and shows where it would act, and clicks nothing. No key yet? Pick **Demo**, a scripted model that needs no key and no network.

### Install with an AI agent

You can ask an AI coding agent to install Colleo. The agent can download and build it; only you can grant macOS permissions, and they must go to **Colleo**, not to the agent's terminal or editor. A permission granted to Terminal, iTerm, Ghostty, Cursor or VS Code does nothing for Colleo.app.

Steps for the agent:

```bash
curl -fsSL https://colleo.ideastone.tech/install.sh | sh      # checks the SHA-256, installs Colleo.app, opens it
# or, from source:
git clone https://github.com/chengmatt416/colleo && cd colleo && make app && open app/build/Colleo.app
```

Steps for you, in the Colleo window that opens:

1. Pick a model and paste its key, or pick **Demo** (no key) or **Local** (Ollama on this Mac).
2. Read what is sent and to whom, and accept.
3. Turn on **Colleo** under System Settings > Privacy & Security > Screen & System Audio Recording, then Accessibility (on macOS 27.3 and later this page is called System & App Protection Override), then Microphone. After Screen Recording, choose **Quit & Reopen**.
4. Hold the talk shortcut (⌃Space by default) and speak, or click the menu bar icon and type.

Then the agent checks what Colleo.app itself is missing:

```bash
cat ~/Library/Application\ Support/Colleo/readiness.json   # an empty problems list when ready
make doctor                                                  # source checkout only
```

The app writes `readiness.json` when it opens and on every request (permissions, whether the model key is saved, the talk shortcut; never a key or your text). In `make doctor`, the section **Colleo.app's own permissions** is the one that counts; the permissions at the top belong to the terminal and matter only for `colleo run` there. If a request does nothing, the answer card names the missing permission and where to turn it on.

**Linux x86_64 preview.** The one-line installer puts the AppImage in `~/.local/bin/colleo`. Running it without arguments checks the connection and exits. For a downloaded AppImage, run `chmod +x Colleo-linux-x86_64.AppImage` and replace `colleo` below with `./Colleo-linux-x86_64.AppImage`.

To try the offline demo with a simulated screen, use two terminals. Start with no other Colleo brain running.

1. Run `colleo brain --provider fake:demo --decider local` in the first terminal. Wait for `brain listening` and check that it says `provider=fake:demo`.
2. Run `colleo client --fake --mode dry-run --text hi` in the second. Look for `ok=true` and a dry-run message. The `--fake` flag simulates the desktop. The first command selects the offline model.
3. Press Ctrl+C in the first terminal to stop the brain.

**Ubuntu package (preview, built from source).** Ubuntu 22.04, 24.04, 26.04 and 26.10, x86_64. A package runs on the release it was built on and all later ones. It is the Mac app's interface on Ubuntu: the bar at the top, the companion, the live preview, plans, drawings, settings, history and the team. It is not on the releases page; build it on your own computer (Rust 1.98.1 from [rustup](https://rustup.rs) first):

```bash
sudo apt install libpipewire-0.3-dev clang curl file dpkg-dev
make deb-linux
sudo apt install ./.scratch/deb/colleo_*_amd64.deb      # remove it with: sudo apt remove colleo
```

- It starts with the setup wizard, a demo model and **Dry run**: no key, no network, nothing touched. It names who gets your screen and waits for your yes. Model keys are kept in your login keyring.
- **Ctrl+Alt+Space** opens the bar, and holding **Ctrl+Space** talks. **Ctrl+Shift+Esc** stops everything on Wayland, **Esc twice** on Xorg.
- On Wayland, Ubuntu asks for your screen each time Colleo connects: press **Share**. The dialog may open behind the app you are in; Colleo says so, and Alt+Tab brings it up. **Drive** and Takeover also need **Allow Remote Interaction** turned on in that dialog.
- Open Chrome and apps made with Electron after Colleo, or let Colleo start at login: one that was open before cannot be read, and Colleo says so.
- Acting on Wayland needs a stop shortcut, which GNOME offers from version 48. On Ubuntu 22.04 and 24.04 (GNOME 42 and 46), let Colleo add it to your keyboard shortcuts when it offers to. Wayland is the better choice wherever you have it: only there does Ubuntu itself ask you before Colleo sees the screen. "Ubuntu on Xorg" works too.
- The package also installs the `colleo` command. If you used the one-line installer before, `~/.local/bin/colleo` comes first in your PATH; delete it to use the package's.

**Python CLI.** With the Python CLI installed, run `colleo run --provider fake:demo --decider local --text hi`. If the demo's usual click falls outside the screenshot, it uses the center instead.

Terminal only, no app:

```bash
make demo                     # scripted dry run, no key needed
make doctor                   # what is missing, and how to fix it, in plain words
```

To test provider access, run `colleo doctor --ping`. This sends a short text request to each
supported provider with a key and may incur charges. It uses your configured model for a matching
text provider and defaults for the others. To test just one model, use
`colleo doctor --ping --ping-spec gemini:YOUR_MODEL_ID`. A ping that returns no text within
20 tokens is inconclusive about model access and appears as a failed check.

## How it works

```mermaid
flowchart LR
    S[Screen stream<br/>change-gated, timestamped] --> P
    V[Voice<br/>partial transcripts] --> D
    D{Decision model<br/>for me? done? risky?} --> P
    P[Planner model<br/>one command per line] -->|each line as it is written| G
    D --> G
    G[Safety gate<br/>rules, risk, confirmation] --> E[Executor<br/>mouse and keyboard]
    E --> M[Your Mac]
    M -->|fresh frames| S
    U[You: Esc twice,<br/>mouse or keyboard] -.->|stop or pause| E
```

## Features

- **Native macOS app.** A menu-bar app with push to talk (hold the talk shortcut, ⌃Space by default), an on-screen companion that shows where it is about to act, and four input modes: Dry-run, Background (works inside another app while your pointer stays put), Drive, and Guide (explains, points and draws, never acts). See [The macOS app](#the-macos-app).
- **Spoken replies, off by default.** Answers are written on screen. Turn on Speak replies (Settings > Voice) and every reply is spoken as it arrives, on your Mac with no key and no network. An OpenAI voice is optional. The talk shortcut (⌃Space by default) or Esc stops it at once.
- **Any model.** One `vendor:model` string picks the planner: OpenAI, Anthropic, Gemini, OpenRouter, Ollama, LM Studio, vLLM or any OpenAI-compatible server. Or your ChatGPT plan, with no API key, through the Codex CLI you already signed in with. No vendor SDKs; every adapter is a thin HTTP client.
- **You choose the models.** Settings > Models has one place for all of them: the model you talk to, who does chores, each colleague, who checks the work, and who goes on when a plan is used up. One choice can hold for the whole team, for one colleague, or for a single step of a plan, also while it runs. Colleo never changes a model by itself. Setup only suggests one, from the public benchmark ([BENCHMARKS.md](BENCHMARKS.md)).
- **Done means tested (Mac app).** A colleague's step counts only after its test has passed, and Colleo runs that test itself. At the end a coordinator who did none of the work tries everything you asked for, sends back what is missing and shows you the list. When nothing could be tested, it says so.
- **Sign in with ChatGPT (Mac).** One click runs the Codex sign-in and switches to your ChatGPT plan, with the usual disclosure first.
- **Full-duplex Live voice (opt-in).** Google's gemini-live-duplex-1 listens while it talks: talk over it and its voice and running actions stop; say "stop" and the work stops. See [Live mode](#live-mode-preview).
- **Consent before the first frame on Windows and Linux.** The client names every hosted service that gets your screen and sends nothing until you agree.
- **Continuous screen.** ScreenCaptureKit capture that only sends changed frames, downscaled and timestamped. Retina and multi-display aware. Hide any app from capture with `--exclude-app <bundle id>`.
- **Voice in.** Live microphone or a WAV file. Partial transcripts are checked while you speak, and the agent starts as soon as the request is complete.
- **Voice that stays on your Mac.** `--stt whisper-local` (Settings > Voice > "Voice stays on this Mac") turns speech into text on a local Whisper server on 127.0.0.1; other hosts, redirects and proxies are refused. See [Voice that stays on your Mac](#voice-that-stays-on-your-mac).
- **Speak your language.** `--stt-language es` (or fr, de, pt-BR, ar, hi, zh, ja, ko, ru ...) goes to speech-to-text and tells the planner how to read you; commands stay English.
- **Instant commands, no model.** "Scroll down", "next tab", "zoom in", "press cmd+t", "click", "type hello", "open Safari", and "again" or "a little more" after a scroll run in about a millisecond with no model call and no key, through the same safety gate and mode as everything else. Anything else goes to the model. See [Command grammar](#command-grammar).
- **Talk while it works (Mac app).** The voice button in the search bar, or Voice conversation in the menu-bar menu, keeps listening with any model. A correction steers the current task, a new request waits its turn, a question is answered, "stop" stops, and other talk is ignored. Settings > Voice > Turn speech into text chooses On this Mac (the default) or Send to provider.
- **Mouse takeover, for one task (Mac app).** Turn it on in the search bar or the menu, or allow it when Colleo asks. Moving the mouse pauses the task until you press Resume; Esc twice stops it. Some web canvases ignore background drags and need this.
- **Work plans (Mac app).** For larger work Colleo asks a few follow-up questions with choices, then proposes a plan: high-level steps, each with its details. Edit, reorder or remove steps, or say what to change, then press Start. Settings can start plans by themselves after a time you choose; touching the proposal stops the countdown. The clipboard button in the search bar makes a plan for any request. A sticky note at the top right shows the progress. When a step fails Colleo adds steps that go another way, and asks you after three tries. Anything you type or say meanwhile is fitted into the plan. A started plan approves nothing risky: those steps still ask.
- **Colleagues for real projects (Mac app, macOS 14 or later).** Set up a small team in Settings > Colleagues: each has a name, a face, a voice, a role and a tool, which is Claude Code, AGY or Codex on your own account. Chores stay with Colleo; project work goes to them. Colleo proposes who does what, and you press Start. See [Colleagues](#colleagues).
- **Easy on the battery.** The screen is read only while an agent, a preview or your phone needs a picture. After that it rests until the next one is needed. Colleo Browser draws a page only during a step or while you look at it.
- **Memory in parts (Mac app).** Colleo remembers what you tell it about yourself as single entries in a small database, sorted into branches such as style, tools and work. The model sees only the names and opens a part when a task needs it. See, correct or delete every entry in Settings > Memory, or turn it off.
- **A purpose for each screen (Mac app).** With more than one screen, Settings > Screens can keep one only for you, fill one with the team's dashboard, and show the windows agents work in on another. All optional. See [Screens](#screens).
- **Live preview (Mac app).** While Colleo works in a window behind yours, a small live picture of that window stays on screen. Click it to enlarge it. Take over pauses Colleo and brings the window forward; Hand back lets it go on.
- **Answer from the keyboard (Mac app).** Once you stop typing, a question takes the keyboard: Return allows, Esc denies, arrows or 1-4 choose.
- **Strokes and games (Mac app).** One `drag` line can follow a whole curve with its own speed, easing, wobble and pen pressure. One `react` line watches part of the screen and answers with keys or clicks on the Mac, without a model call.
- **Commands run as they stream.** The planner writes one command per line (`click`, `type`, `press`, `drag`, `scroll`, ...) and each line runs the moment it is complete.
- **A browser for your team (Mac app, optional).** Install Colleo Browser in setup or Settings > Browser, and websites are used in the background, much faster than through the screen. It is built on [Ardia](https://github.com/ardia-browser/ardia), with two engines: Chromium for the most websites and WebKit for less memory. Your team picks the engine for each website, or you fix one; sign-ins stay the same in both. It reads several pages at once, fills in forms, and asks before a step that sends, buys, posts or deletes, also in Auto mode. Sign in to a website once yourself, copy single sign-ins from Chrome, Arc, Brave, Edge, Vivaldi or Opera, or import everything with Ardia's own import. A colleague can show you a page live on the stage, where you can click and type yourself, or hand it over to your own Ardia and take it back: the address, sign-ins, typed text and scroll position move along, passwords and card numbers never do. If you use Ardia, your team can also work in it all the time.
- **Sandboxes and virtual machines (Mac app, optional).** Small Linux computers inside your Mac for programs you do not trust, tests and private work. Turn them on in Settings > Sandboxes (Apple silicon, macOS 26 or later). Your team makes one when it needs it, or you do, and chooses its system, cores, memory and disk. There are three levels: Open has the whole internet, Closed reaches only the usual download servers and asks you for any other address, and "Stays on this Mac" has no way out at all and lets only a model on this Mac work in it. None of them can reach your Mac or your home network: they have no network card, only one door that Colleo guards. An unused one is switched off, a finished one goes to the archive, and nothing is deleted unless you choose a number of days. Virtual machines work the same way with a whole system of their own (Debian, Ubuntu or your own disk image), start slower and need more memory. They are new: the code is there, but no virtual machine has been tested on a real Mac yet. The Ubuntu package has sandboxes too, without virtual machines: [Podman](https://podman.io) holds them without root, with the same levels, the same one door and no network card. They share your system's kernel, so their walls are thinner than those on a Mac. Do not open known malware in one.
- **Fast decision model.** Bounded questions (is this speech for me, is the step done, is this action risky, is the plan stale) go to a typed decision backend: OpenAI Decisions, structured output from any provider, TypeSafe, or an offline heuristic.
- **Realtime and computer-use models.** OpenAI Realtime, Gemini Live and Gemini Computer Use are supported providers.
- **Live mode (preview).** An always-on voice and screen session: one realtime model hears you, watches the screen and acts through tools while you talk. See [Live mode](#live-mode-preview).
- **Six clocks.** Every action logs observation, transport, inference, dispatch, app response and feedback time to local JSONL. `colleo replay` prints the table; `colleo bench` measures capture and provider latency.
- **MCP server.** `colleo mcp` lets other agents (Claude Code, Codex, Cursor) watch the screen, start tasks and send commands through the same safety gate. See [Use it from other agents](#use-it-from-other-agents-mcp).
- **Brain server.** `colleo serve` runs the planner, decision model, safety gate and task list behind a local WebSocket. The macOS app streams frames and audio to it.
- **Out of your way.** The app acts in Background mode by default and asks only before sending, deleting, paying or entering a password. Esc twice stops everything. The command line stays dry-run unless you pass `--live`. See [Safety](#safety).

## Command line

`make app` (or `make brain-only` to skip the app) puts the `colleo` command in `.venv`. To install by hand instead:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"            # add ,voice for the microphone: ".[dev,voice]"
```

For the command line only, grant Screen Recording, Accessibility and Input Monitoring to the terminal you run it from (the Mac app needs them on Colleo itself), then check your setup. `doctor` shows the terminal's permissions and Colleo.app's own, which API keys it can see (names only, never values), the selected model and whether its key is available (here, and in the app), and which models answer, then lists what to fix in plain words, with the exact System Settings page to open:

```bash
colleo doctor
```

Dry run on your real screen. It prints the commands and the OS events they would cause, and injects nothing:

```bash
export OPENROUTER_API_KEY=...       # and OPENAI_API_KEY for the decision model
colleo run --dry-run --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

When the dry run looks right, go live. Colleo asks you to confirm first. Press **Esc twice** within one second to stop everything; touching the mouse or keyboard pauses the agent.

```bash
colleo run --live --text "search for Jev in the browser" \
  --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

Talk instead of typing:

```bash
colleo run --voice --provider gemini:gemini-3.1-flash-lite           # microphone
colleo run --voice-file hello.wav --provider gemini:gemini-3.1-flash-lite
colleo run --voice-file hola.wav --stt whisper-local --stt-language es   # voice stays on this Mac (below)
colleo replay runs/                                                  # timing table of the last run
```

### Voice that stays on your Mac

`--stt whisper-local` (in the app: Settings > Voice > "Voice stays on this Mac") turns speech into text on a Whisper server on this Mac. Colleo sends the audio only to a literal loopback address (127.0.0.1 or ::1), never follows a redirect, ignores proxy settings for this call and sends no key. Live mode is refused while it is on, because Live streams the microphone to its model. The text of your request still goes to the model you picked. No model is bundled; install the server once (tested with whisper.cpp v1.9.5, commit `d1be6fde11ac6e0407606b4e42fe72d34add8037`):

```bash
git clone --depth 1 --branch v1.9.5 https://github.com/ggml-org/whisper.cpp
cmake -S whisper.cpp -B whisper.cpp/build -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_SERVER=ON -DWHISPER_SDL2=OFF -DWHISPER_CURL=OFF
cmake --build whisper.cpp/build -j 8 --target whisper-server
curl -L --fail -o whisper.cpp/models/ggml-base.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin
shasum -a 256 whisper.cpp/models/ggml-base.bin   # 60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe
whisper.cpp/build/bin/whisper-server --host 127.0.0.1 --port 8178 \
  --inference-path /v1/audio/transcriptions -l auto -m whisper.cpp/models/ggml-base.bin
colleo doctor --stt whisper-local --stt-language es   # does the local server answer?
```

Use a multilingual model (not `.en`) for other languages, and `-l auto` (the server's own default is English). Another port: `COLLEO_WHISPER_LOCAL_BASE_URL=http://127.0.0.1:PORT/v1`. `--stt-language` takes an ISO 639-1 code (`es`, `fr`, `de`, `pt-BR`, `ar`, `hi`, `zh`, `ja`, `ko`, `ru` ...).

Per-app notes are instructions the model follows in one app only. They are sent with a request only while that app is the target app or in front, never for other apps, and they never turn confirmations off. Up to 10 apps, 5 notes each; stored in `~/.colleo/app-notes.json`. In the app: Settings > Privacy > Notes for one app, which lists the apps that are running under the names your Mac gives them (so on a French Mac, Mail is Courrier). Set `app_notes = false` in the config to never send them:

```bash
colleo notes add Mail "Sign emails with 'Best, Sam'"
colleo notes                                                         # list them
colleo notes remove Mail                                             # or: colleo notes clear
```

## Live mode (preview)

Live mode keeps one realtime multimodal model connected: it hears you continuously, sees the screen as it changes (about one frame per second while you talk, fewer when idle) and acts through tool calls while you are still speaking. It is separate from the `--live` flag, which only turns off dry-run.

- **Tools.** `act` runs command lines, `find` resolves a described target from the target app's accessibility tree first and falls back to a grounding model, `check` asks the decision model whether something is done, `say` shows text in the speech bubble, and `task` hands longer multi-step work to the regular planner.
- **Same safety.** Every action goes through the same gate as the rest of Colleo: confirmation for sends, deletes, payments and credentials, the Dry-run, Background and Drive modes, and Esc twice. Raw coordinates are only accepted near something `find` returned.
- **Privacy.** Live streams your voice and the whole screen to the Live model while it is on. In Private mode only the app you pick is captured and read: accessibility lookups read that app only and anything outside its windows is masked out of the frames. Password field values are never read in either mode.
- **Providers.** `live_provider` in `colleo.toml`: `gemini-live:<model>` (default) or `openai-realtime:<model>`. `qwen:<model>` (Qwen Omni realtime) is experimental and untested: the CLI can use it, the app never offers it. `fake:fixture` runs offline for tests.

Turn it on with **Live** in the app's popover, or headless with `app/build/colleo-client connect --target-app FixtureApp --mode background --live`. The headless client sends no microphone audio: Live sees the screen but does not hear you, so it is for tests and benchmarks, and its optional overlay never shows Listening. To talk to Live, use the app. `colleo bench live` compares Live mode with the planner loop on `FixtureApp`. It reports the runs, success rate, and median and p95 latencies. For the first action it also splits the time into capture to model response, model response to input posted, and posted to result back. Add `--clients headless,overlay` to run the same requests with the companion overlay the app shows. Every run, failures included, goes to `results.json`.

Live mode is a preview. Results with real models are still being measured, and the OpenAI Realtime backend has not been run against the live API yet.

## The macOS app

Colleo for Mac is a menu-bar app in `app/` (Swift, macOS 14 or later). It captures the screen, streams it with your voice to the Colleo brain, and runs the brain's commands. Build it with the Command Line Tools; Xcode is not needed.

```bash
make app                             # .venv brain + app/build/Colleo.app, ad-hoc signed
make app-debug                       # same with a faster debug build
```

Every ad-hoc build has a new signature, and macOS ties Screen Recording, Accessibility, Input Monitoring and Microphone to it, so after a rebuild those permissions quietly stop working (System Settings still shows them on, for the old build). If you rebuild often, use `make app-stable`: it creates a self-signed signing identity in its own keychain on the first run (`app/scripts/local-identity.sh`) and signs every later build with it, so the permissions you grant once are kept. The identity stays on your Mac and is not a Developer ID. Switching an existing install from ad-hoc to `make app-stable` needs one last round of granting.

When nothing answers at the brain URL (`ws://127.0.0.1:8765/v1/session` by default), the app starts the brain from this folder's `.venv` (or with `uv run`) using the model you picked, and stops it when you quit. The key you paste in onboarding or Settings is stored in your login Keychain and handed only to that brain process, as its environment: never over the network, never to files or logs. Saving a key or picking another model restarts that brain, so a pasted key works right away. If something is missing, the popover says what to run. The brain's log is `~/Library/Logs/Colleo/brain.log`.

To run the brain yourself (another port, a remote machine, your own keys from the environment), start it first and the app uses it as is, or turn off "Start the brain automatically" in Settings. Keys saved in the app are not sent to a brain you started; export them before `colleo serve`:

```bash
colleo serve --provider openrouter:anthropic/claude-haiku-5.5 --decider openai:gpt-6-luna
```

**Talk: hold ⌃Space** (Control and Space) from any app, and let go when you are done. The default is ⌃⇧Space (Control+Shift+Space) on a Mac with more than one keyboard layout, because macOS switches the input source on ⌃Space there. Or type in the popover. The shortcut is shown on the last onboarding screen, under the popover's ask field and in Settings > Shortcuts. Before you have a model key, try an instant command such as "scroll down" from the onboarding dry run.

If short push-to-talk clips are transcribed in the wrong language, add an ISO 639-1 language code (such as `fr` for French or `zh` for Chinese) at the top level of the brain's `~/.config/colleo/config.toml`:

```toml
stt_language = "fr"
```

Restart the brain for the change to take effect (quit and reopen the app if it starts the brain for you). For a brain you start yourself, you can also set `COLLEO_STT_LANGUAGE=fr`. The code goes to speech-to-text (OpenAI, Groq, a compatible server, whisper-local or Gemini) and tells the planner how to read you; Live mode detects the language itself. Leave it unset or empty to keep automatic language detection.

The on-device Canary model uses this setting for English (`en`), French (`fr`), German (`de`) and Spanish (`es`). With `auto` or another language, Canary keeps its usual language preference. On-device Parakeet and Whisper still detect the language themselves.

**Permissions.** Onboarding walks you through each one and opens the right System Settings page.

| Permission | Why |
|---|---|
| Screen Recording | frames for the model |
| Accessibility | pressing buttons, focusing fields and inserting text; posting input; noticing when you touch the mouse or keyboard |
| Microphone | push to talk, open only while the talk shortcut (⌃Space by default) is held |
| Input Monitoring | only if macOS refuses the listen-only input tap without it |

If screen capture cannot start, the overlay says why. Check Screen Recording for Colleo under System Settings > Privacy & Security; after granting it, quit and reopen Colleo, since macOS applies the permission only to a new launch. In Private mode, select an app and keep its window visible on the current desktop, then reconnect. Private mode never falls back to sharing your whole display.

**Four modes.** Pick one in the popover.

| Mode | What it does | Your pointer | When you touch the mouse or keyboard |
|---|---|---|---|
| Dry-run | Plans the input and shows the companion at the target. Posts nothing. | untouched | the current command stops |
| Background (app default) | Acts in the app it is working on through Accessibility (press, focus, insert text), else sends input to that app only. Another app can stay in front. | never moves | nothing: keep working in other apps |
| Drive | Uses the real mouse and keyboard, like a person. Needs "Allow Drive mode" in Settings. | moves | you take over: the command stops and held keys and buttons are released |
| Guide | Answers "how do I...?" out loud, then flies the companion to the right spot with a label and can circle, highlight or draw an arrow. Never clicks or types: the app refuses every acting command in this mode. | never moves | nothing: you are meant to follow along |

In Drive and Dry-run, moving the mouse or typing can interrupt a request while the model is still planning. Use the confirmation prompt normally when Colleo asks for approval.

In every mode, **Esc twice** within one second stops everything. Actions that need your confirmation show a countdown pill with Cancel and Now:

The companion shows what Colleo is doing at a glance:

In Background mode, Colleo checks that Cmd+A selected the entire text field before replacing its contents.

Background mode is tested end to end against `FixtureApp`, a small test app in the package: Colleo typed into its search field and pressed Search, the result label read back "Results for Jev" through Accessibility, and the frontmost app stayed the same.

For scripts and CI there is a headless client with the same stack and no UI:

```bash
app/build/colleo-client doctor           # permissions, displays, keyboard layout
app/build/colleo-client connect --brain ws://127.0.0.1:8765 --mode background --target-app FixtureApp
```

Swift tests run offline (no capture, no microphone, no posted input; one test starts the brain from `.venv` on a free local port when it exists):

```bash
cd app && ./scripts/test.sh                # use this rather than plain `swift test` with only the Command Line Tools
```

### Quick call

Press ⌃⇧C, the phone in the bar, or Start a call in the menu, and talk. The line stays open until you hang up, also while a task runs and after it ends. Nothing has to be held or pressed.

- A model judges what you mean, in any language: a new request, a change to the running task, something for later, a question, "go ahead" for a plan, stop, or the end of the call. Small talk and words for someone else are ignored. If no model answers in time, simple word rules decide.
- A bare "stop" while a task runs never waits for a model.
- Colleo answers aloud and is quiet as soon as you speak. Mute and hang up are in the bar. Hanging up leaves a running task running.
- Plans start by themselves after the countdown. Allowing a risky step still takes a click or a key.

### Colleagues

Open Your team from the menu bar and add your colleagues one by one, then ask for project work as usual, for example "Add a contact form to my website". Say a name first ("Mia, fix the login") to give it to one colleague.

- **Their tool and model.** Each colleague works with Claude Code, AGY or Codex and any model your account has there. Change it in the menu next to their name, or just say it: “Mia, switch to Opus”. It holds at once, also in the middle of a step; the new tool gets the plan, the chat and the work so far.
- **Their own copies.** Every colleague works in a separate git clone and never in your folder. macOS locks each one (`sandbox-exec`) so that it can write only there. Finished work is collected in a shared copy; your project changes only when you hold the Merge button until it is full. The team stays after a merge, so you can go on talking and give more work. Changes you have not committed are not in their copies.
- **They ask first** for anything outside their copy, such as pushing, and for using your whole screen. For the screen you can answer "always"; Settings > Colleagues takes that back. While a colleague has the screen, a coloured frame shows who. Touching the mouse pauses it.
- **Apps.** They can look at the screen and hand Colleo small tasks in apps, several at once in different apps. Each has a live preview you can enlarge or take over.
- **Where you follow them.** The island at the notch shows how the whole project is going, brings news, and holds a question until you answer. The sticky note shows every step. The dashboard has every project with its plan, the board with what colleagues posted, and the stage with their live windows. The team chat is a window of its own. A Mac notification comes only when you are away or the island is off.
- **A dashboard that moves.** Colleagues, steps, cards and live windows travel from screen to screen instead of being swapped, and any move can be interrupted. Cards on the board can be dragged and thrown into another place. Settings > Colleagues has Calm, Lively and Showy, and an optional soft sound when a project is finished or needs you. With Reduce Motion on in macOS nothing travels. The phone and iPad app moves the same way and has its own setting; in Sidecar it stays calm, so nothing moves under the Pencil.
- **Meetings.** Everyone pauses and attends. Talk normally or type; one answers at a time in their own voice. At the end you confirm the notes, and each colleague gets their part.
- **Walkie-talkie.** Hold ⌃⇧T, say a name and a few words, let go. Without a name it goes to the colleague you spoke to last; "everyone" reaches all.

Speech in meetings and over the walkie-talkie becomes text on your Mac only.

### Languages

The Mac app, the phone and iPad app, the account pages and the website speak 33 languages. The Mac app follows your Mac; choose another in Settings. The phone follows the phone, or its own setting. The Windows and Linux previews are in English.

Most translations were made by a model and checked by a script for lost names and values, not read by a native speaker. The privacy policy and the terms are in English only. To fix a sentence, edit `src/colleo/lang/src/<code>.txt` (see [CONTRIBUTING](CONTRIBUTING.md#translations)).

### Phone and iPad

Settings > Phone & iPad puts a small server into **your own** Cloudflare account and connects your devices to it. Your Mac calls out to that server, so its address may change and nothing has to be opened at home.

1. **Create a key at Cloudflare.** Colleo opens the page with the permissions filled in. If "Access: Service Tokens" is missing, add it with Edit.
2. **Paste it.** Colleo sets up the server, an R2 bucket for pictures and the sign-in, checks from outside that a stranger is turned away, and forgets the key. If that check fails, the address is closed again.
3. **Scan the code** with your phone or iPad, sign in with your email or your Cloudflare login, and enter the six digits. The code works once, for ten minutes. On an iPhone or iPad, add the page to the Home Screen first: only then does iOS allow notifications.

Cloudflare Access (Zero Trust) guards every page from the start and lets in your email and every member of your Cloudflare account, including members you add later. They sign in with their Cloudflare login. The server checks that sign-in again itself, and each device also needs its own pairing, which you can remove in Settings.

On the phone you switch projects at the top and choose a channel: plan, chat, board, or your Mac, where you type as in the search bar. You can hold to talk to the team, post notes, photos and drawings, answer questions, and watch a colleague's window. You can also create, change and remove projects and colleagues, tidy the board, and change most settings of your Mac. A new project gets its own folder in `~/Colleo` on your Mac, or shares the folder of another project. While you watch a screen or window, you can type what to do next right below it, and questions appear there too. On an iPad the plan, live windows and the board sit side by side, you can draw on any picture or live window with the Pencil and send it, and a question fills the screen. Live windows get smaller or pause when the connection is slow. Watching your own screen is off until you allow it, and the mouse takeover, turning off Colleo's questions, keys and macOS permissions stay at the Mac.

**Controlling your Mac.** Off until you turn on "Phones may control this Mac" in Settings > Phone & iPad (only possible on the Mac). Then, while you watch your Mac's screen, **Control** hands its mouse and keyboard to that phone or iPad. Switch at any time between touch (tap where you want to click) and trackpad (move the pointer), and between your phone's keyboard and a drawn computer keyboard. With the phone's keyboard, **Live** types each letter as you go and **Field** sends the text when you are done. Two fingers enlarge the picture on the phone only. The prompt waits in the round button at the lower right. A pill on the Mac names the device and has **Stop**; control also ends when the phone is locked, leaves the page or is silent for six seconds. One device controls at a time. Clicks and typed text, passwords included, pass through your own Cloudflare server and are not stored there, but they are not end-to-end encrypted.

**Sidecar.** An iPad you connect as a second screen shows the same app by itself, straight from your Mac, without the server. Settings > Screens can change that, or choose it for any other screen. In Sidecar, macOS passes on the Pencil as a pointer but uses fingers mostly for scrolling, so tap with the Pencil there.

### Screens

Each connected screen can be Shared (the default), Only mine, Dashboard, Agents at work, or iPad. On a screen that is only yours Colleo never clicks, types, looks or puts a window; an app an agent opens there is moved to a shared screen, and an app you keep there cannot be used by an agent. With one screen nothing changes. If you leave no screen shared, agents use one anyway, and Settings says which.

## Use it from other agents (MCP)

`colleo mcp` serves MCP over stdio. For HTTP, set `COLLEO_MCP_TOKEN` to a random secret generated with `openssl rand -hex 32`, start `colleo mcp --http 127.0.0.1:8766`, and send `Authorization: Bearer <token>` on every request to `http://127.0.0.1:8766/mcp`. Put your provider keys in the environment the server starts in. If a client cannot find `colleo`, use the full path from `command -v colleo`.

Claude Code:

```bash
claude mcp add colleo -- colleo mcp
```

Codex (`~/.codex/config.toml`):

```toml
[mcp_servers.colleo]
command = "colleo"
args = ["mcp"]
```

Cursor (`.cursor/mcp.json`):

```json
{ "mcpServers": { "colleo": { "command": "colleo", "args": ["mcp"] } } }
```

Tools:

| Tool | What it does |
|---|---|
| `colleo_observe` | Latest screen frame plus label, mode and tasks |
| `colleo_run_task` | Start a task (`text`, `mode`, optional `provider` and `decider`); returns a task id |
| `colleo_task_status`, `colleo_tasks` | Follow one task or list them |
| `colleo_act` | Send command lines, validated and passed through the safety gate |
| `colleo_decide` | Ask the decision model typed questions about the current frame |
| `colleo_point` | Hand one mouse step (`Click the "Apply" button`) to the optional pointer lane |
| `colleo_stop` | Stop the planner and cancel pending commands |
| `colleo_set_mode` | Switch between `dry-run`, `background`, `drive` and `guide` while idle |

Run `colleo serve` with the app connected and the MCP server drives the app through the same brain. With no app connected, it captures the screen itself and runs in dry-run only.

## Use any model

| Provider string | Uses |
|---|---|
| `openai:<model>` | OpenAI Responses API, streamed |
| `openai-realtime:<model>` | OpenAI Realtime over WebSocket |
| `anthropic:<model>` | Anthropic Messages API, streamed |
| `gemini:<model>` | Google Gemini, streamed |
| `gemini-live:<model>` | Gemini Live API (audio and frames in) |
| `gemini-computer-use:<model>` | Gemini Computer Use, actions converted to commands |
| `openrouter:<model id>` | any model on OpenRouter, e.g. `openrouter:anthropic/claude-haiku-5.5` |
| `deepseek:<model>` | DeepSeek Chat Completions, streamed with thinking off, e.g. `deepseek:deepseek-flash` (`deepseek-v4-pro` cannot read images) |
| `groq:`, `mistral:`, `xai:`, `qwen:`, `moonshot:`, `zai:`, `together:`, `fireworks:`, `cerebras:<model>` | those services, each with its own key. In the app, paste the key and choose from the models the service lists |
| `vercel:<model>` | any model on Vercel's AI Gateway |
| `ollama:<model>`, `lmstudio:<model>`, `vllm:<model>`, `openai-compatible:<model>` | local or self-hosted servers |
| `chatgpt:` or `chatgpt:<model>` | your ChatGPT plan, no API key: runs the Codex CLI you installed and signed in with (`codex login`), locked down (no shell, apps, web search or MCP servers, read-only, ephemeral) to one tool that returns command lines. In the app: Settings > Models > Use my ChatGPT plan |

**Subscriptions.** The main model takes an API key, a ChatGPT plan (through Codex, with your own sign-in) or a local model. Claude plans are not accepted there, because Anthropic allows them only in its own tools. The same is true of an Antigravity (AGY) plan: it is off, and Settings > Model & Voice > More options can turn it on, marked **SUPER RISKY**, because Google may suspend your account for it. **Whole chores** are different: under Settings > Model & Voice > Who does chores, AGY and Claude Code can take a chore from start to finish. This is the **STABLE** connection: the official program runs unmodified, with your own sign-in, one chore at a time, and works through Colleo's safety gate. Anthropic has not said whether an app may start Claude Code this way. More options also has a **RISKY** connection for each, off by default: the program only answers and Colleo does the steps itself. With Claude Code that is about a third faster; with AGY it gains little. Google's terms do not allow it and Anthropic's may not, so either company may limit or close your account. You choose the order; when a plan is used up the next one takes over, and a paid API key asks first. Colleagues run those tools themselves (Claude Code, Codex, AGY), unmodified and on your own account. **Settings > Colleagues** installs each one with its maker's installer and opens its sign-in. Check your plan's terms and limits before leaving a team to work alone.

**When it stops.** A task has no turn or time limit: the agent ends it, or you do. Set `max_turns` or `max_seconds` in the config if you want one.

Decision models (`--decider`): `openai:gpt-6-luna` (OpenAI Decisions API), `structured:<provider string>` (JSON answers from any provider above), `jev` (TypeSafe), `jev:openrouter:typesafe/jev-1.14` (Jev through OpenRouter's Decisions API, same OpenRouter key as the planner), `nemotron` (NVIDIA Nemotron 3.5 Decision 8B on your own vLLM or SGLang server, no key, text only: frames are not sent, the safety gate keeps its offline check as a floor, a malformed or empty reply asks instead of running, and Live mode's `check` tool and MCP `decide` do not work; `COLLEO_NEMOTRON_BASE_URL`, default `http://127.0.0.1:8000/v1`), `local` (offline heuristics, used when no key is set).

With `run --voice`, Colleo keeps listening if speech-to-text fails or the decision model cannot tell whether you were addressing it. While waiting for the first request, it reports each kind of failure once and points you to `--stt` or `--decider`.

With `run --voice-file`, the decision model checks whether you were addressing Colleo. If the model gives no answer, Colleo skips that utterance and keeps listening. When the file ends without an accepted request, the command exits with code 3 if transcription or a decision failed, or code 1 for silence or background speech alone.

Speech-to-text (`--stt`) for push to talk: `openai:gpt-4o-mini-transcribe` by default, `deepseek:asr`, `gemini:<model>`, or on this computer, with no key (table below). `colleo serve` and the app use `deepseek:asr` by themselves when DeepSeek is the model and no OpenAI key is set.

| Model | Download | Notes |
|---|---|---|
| `parakeet:v3` | 670 MB | recommended, 25 European languages |
| `canary:180m-flash` | 580 MB | English, French, German or Spanish, selected with `stt_language` or your system preference |
| `whisper:small` | 250 MB | 99 languages, weaker on single words |
| `whisper:turbo` | 1.1 GB | 99 languages, slow on Intel Macs |

**Apple Speech** is the light choice: it is part of macOS, needs no key and no Colleo download, and suits Macs with less memory. Pick it in Settings > Voice (brain spec: `--stt apple`, only with the Mac app). On macOS 26 and later it asks for no permission, and with "Detect automatically" it listens in your Mac's languages and English and keeps the text it is surest of. macOS downloads a language file from Apple the first time. Recordings from a paired phone use the speech you picked, and Apple Speech when that cannot work.

In the app, download and pick one in Settings > Voice. From the command line: `colleo speech-model install parakeet:v3`, then `colleo serve --stt parakeet:v3`. The speech engine (ONNX Runtime, about 121 MB) comes with Colleo.dmg; a source install adds it when its Python is 3.12 or 3.13 (`make app`, or `pip install -e '.[local-stt]'`). Nothing installs Python packages later: Settings > Voice only downloads the model. While a model here is in use, your voice stays on this Mac and Live mode stays off. Files come from Hugging Face, pinned to a revision and checked by SHA-256; a copy already downloaded by Handy is reused. After that, transcription is offline. Parakeet and Canary are by NVIDIA (CC BY 4.0), Whisper by OpenAI; the ONNX files are by istupakov and onnx-community.

To remove a downloaded model, run `colleo speech-model remove <model>`, for example `colleo speech-model remove parakeet:v3`. If Windows says a file is in use, close the program using the model and retry. The command prints `missing` once the model folder is gone.

Keys are read from environment variables (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, ...) at call time and never written to disk. Use another variable name with `--key-env anthropic=MY_CLAUDE_KEY`. See `.env.example`.

Pointer lane (optional): with `COLLEO_POINTER=dexter` and `COLLEO_DEXTER_URL=ws://host:port/ws` pointing at a running Dexter-1 server, the planner can write `point "Click the \"Apply\" button"` and a small pointer model finds the target. The clicks, scrolls and drags it returns go through the same safety gate and modes. It only sees frames of the one app the client targets. On an M1 Pro (MLX) a step takes about 0.95 s; a 4090-class GPU is built for about 0.13 s. `colleo doctor` checks the connection. The instruction text and the app's frames go to that server: for a remote one use `wss://` or an SSH tunnel and set `DEXTER_SERVER_KEY` (server) and `COLLEO_DEXTER_KEY` (Colleo); `ws://` to another host is refused unless `COLLEO_DEXTER_ALLOW_CLEARTEXT=1`.

## Why it feels fast

- **Continuous screen, not screenshot turns.** Frames stream in as the screen changes, so the planner always sees a recent picture without waiting for a capture step.
- **Commands dispatched line by line.** The first click runs while the model is still writing the second line.
- **Quick judgments on a decision model.** Yes/no and pick-one questions go to a model built for them instead of the planner. On one screenshot, five typed judgments took 736 ms on the OpenAI Decisions API versus 2,619 ms to first text on the Responses API (single run, not a benchmark).
- **Risk checks overlap with streaming.** Each command is assessed as soon as its line arrives, so safety does not wait for the whole reply.

### Latency

From releasing the talk keys to the first acknowledged action, 20 runs each on an Apple M1 Pro, offline, with a simulated app that acknowledges in 20 ms:

| Request | Colleo alone (model answers at once) | With measured model times |
|---|---:|---:|
| Instant command ("scroll down"), no model | 23 ms p50, 27 ms p95 | 24 ms p50, 33 ms p95 |
| Type into a field (element command) | 46 ms p50, 56 ms p95 | 1,232 ms p50, 1,408 ms p95 |
| Click a pixel (waits for the safety decision) | 45 ms p50, 49 ms p95 | 1,678 ms p50, 1,816 ms p95 |

The model adds its time to first token: 1.2 s median for Gemini 3.1 Flash Lite through OpenRouter in our live runs. A pixel click also waits for one safety decision, about 0.4 s median on the OpenAI Decisions API; typing one plain line into an ordinary text field is checked locally instead, in microseconds. Speech to text is not included: add the time of the speech model you pick. Live mode (Gemini Live by default) hears, sees and answers in one session and is not in these numbers. Raw runs and the full tables: [BENCHMARKS.md](BENCHMARKS.md), "Push to talk".

Measured from the end of speech to feedback, the first action and the first answer: [BENCHMARKS.md](BENCHMARKS.md). The benchmark runs offline with no model or network (`make bench-speed`), and the page is rendered from the committed raw runs.

## Command grammar

```
move X Y            click X Y [left|right|middle] [xN]     double X Y
drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
press KEY[+KEY]     hold KEY | release KEY                  wait MS
hold mouse [left|right|middle] | release mouse
inspect X Y W H     say "short spoken reply"                done "summary"
task add "..." | task activate ID | task done ID | note "..."
point "Click the \"Apply\" button"   (pointer lane, when configured)
press #N            type #N "text"      focus #N             (accessibility element N)
open "Safari"       open "Downloads"                        (open an app or a folder)
open "https://example.com"   open "mailto:hello@example.com"  (Mac app, web page or mail draft)
point X Y ["label"] | point #N ["label"]                     (Guide mode: show, never act)
circle X Y R        arrow X1 Y1 X2 Y2   highlight X Y W H    clear   (ink on the overlay)
```

**Instant commands.** These requests skip the model: the brain matches them first and sends the lines above through the same safety gate and mode.

| Say or type | Runs |
|---|---|
| scroll up / down [N], scroll down a bit | `scroll` at the pointer (push to talk) or the screen centre |
| next tab, previous tab | `press control+tab`, `press control+shift+tab` |
| zoom in, zoom out | `press cmd+=`, `press cmd+-` |
| press cmd+t, press return | `press ...` |
| click, double click, right click | at the pointer when you release the talk shortcut (⌃Space by default) |
| type hello, type "see you at 5, ok" | `type "..."` (quote text that reads like a task) |
| open Safari, open the Downloads folder | `open "..."`: Background opens without taking focus, Drive brings it forward, Dry-run only checks the name |
| open example.com, open github.com/trending | The Mac app adds `https://` to a bare domain with a real top-level domain and opens it in the default browser. One spoken full stop is dropped ("Open Amazon.com."); an app name such as "Open Notes." still opens the app. Private mode requires the shared browser. |
| open mailto:hello@example.com?subject=Hello%20there | Start a draft in the default mail app. Only `subject` and `body` are supported. Private mode refuses mail drafts. |
| again, a little more | repeats the last scroll (or half of it) within 15 seconds |

On macOS, `open` can use an app's localized display name even when the Mac uses a different language. After trying filenames and running apps, Colleo checks names and bundle identifiers in the usual Applications folders. A translated name never wins over another app's filename, bundle identifier or Info.plist name. If several installed apps match at the same level, nothing opens: use the exact filename or the bundle identifier. In Private mode, `open` still opens only the shared app, whichever of its names you use.

Coordinates are screenshot pixels; the executor maps them to screen points. When the app limits itself to one target app, each turn also lists that app's accessibility elements as `#N`, and the model can act on an element by its number instead of guessing pixels. The app checks the element again right before acting and refuses if it changed.

For models that use a 0–1000 grid, Guide scales each point of a pen or marker stroke to the screenshot. It clips the bounds of boxes, highlights, ellipses and eraser marks to the frame. If both ends of a line or arrow land on one pixel, Guide rejects it.

## What leaves your computer

While Colleo runs, it streams your screen to the model you pick, like other screen agents. The first time, one screen says so before any frame is sent: "Colleo sends your screen, your voice and the text of the app you are using to <provider>, while it is running." You accept it once. While it is connected, the menu bar shows what goes where: "Screen → OpenAI" while it works for you, "Shared with OpenAI when you ask" while idle, and "OpenRouter (Google model)" when a router passes your request on.

The Windows and Linux previews do the same in the terminal. A run with `--text` prints the hosted services the brain reports and waits for Enter before the first frame; `--yes` accepts on the command line. The answer is kept in `~/.colleo/client-consent.json`, and a run that names a service you have not accepted asks again. A run without `--text` only checks the connection and sends no frame. `--fake` sends a test image, never your screen, and does not ask.

| What | Whole screen (default) | Private mode (one app) |
|---|---|---|
| Screen frames | Every window on the display you use | That app's windows only, the rest black |
| Voice | While you hold the talk shortcut (⌃Space by default), or always while Live is on | Same |
| Accessibility text | The app being acted on; never password fields | That app only; never password fields |

| Who gets it | What | How often |
|---|---|---|
| Your model (OpenRouter, OpenAI, Anthropic, Google, DeepSeek) | Newest frame, task, accessibility text, your notes for the app in use | Once per planning turn |
| Live model (Google by default, or OpenAI) | Voice and screen | While Live is on: about 1 frame a second while you talk |
| Anthropic (Claude Code), Google (AGY) or OpenAI (Codex), if a colleague works with it | What that tool reads in the project copy, your messages to the team, and screenshots it asks for | While a project runs |
| Google (AGY) or Anthropic (Claude Code), if it is in your list under Who does chores | The chore, screenshots and accessibility text of the app in use, your notes for that app, and what Colleo remembers about you that the chore needs | While it does a chore |
| DeepSeek, if it is your model, no OpenAI key is saved and no speech model on this Mac is selected | Push-to-talk audio | Per push to talk |
| OpenAI, if its key is saved | Push-to-talk audio, unless a speech model on this Mac is selected; the action and frame for the safety check | Per push to talk; per click or typed text |
| Your own Cloudflare account, only if you set up the phone app | Projects, plans, team chat, board files, questions, and the titles and replies of your tasks; a live window or your screen only while you watch it; clicks and typed text only while you control your Mac, never stored. Behind your sign-in, but not end-to-end encrypted | On every change while the phone app is set up |
| Your model, or the tool of the colleague at work, if you installed the browser plugin | The text of the web pages it opens, and pictures of them when it asks for one. Sign-ins and cookies stay on your Mac, in Colleo Browser and in your own Ardia if you hand a page over | While it uses the browser |
| Your model, or the tool of the colleague at work, if you installed sandboxes | What programs print in a sandbox, and files taken out of it. With the level "Stays on this Mac": nobody. Only a model on this Mac may work in it, and your phone app hears only that the task is done | While it uses a sandbox |
| The notification service of your phone (Apple, Google or Mozilla) | An encrypted message it cannot read | When something needs you or is finished |

A local model keeps it all on your Mac. Settings > Privacy switches between the whole screen and Private mode.

## Safety

Colleo acts for you and stays out of your way, and you can always stop it:

- **Background by default in the app.** It acts in your apps while your pointer stays put. Dry-run (plans, posts nothing) and Drive (real mouse and keyboard, its own opt-in in Settings) are one click away. The command line stays dry-run unless you pass `--live` and confirm.
- **Auto or Permission mode.** The Mac app starts in Auto mode, which acts without asking. In Permission mode, sending a message or email, deleting, purchases and payments, and entering credentials ask first, and so do quitting an app and closing a window or tab. Switch in Settings > Safety; quitting an app and closing a window or tab still ask.
- **Asks, does not block.** What looks like a dangerous command is shown to you with a warning, and runs only if you allow it. If you say no, the step is left out, it is not asked again in that task, and the task goes on. After three refused steps it stops.
- **Smart safety check (Mac).** With Apple Intelligence (macOS 26 or later), the model on your Mac names what each step does: send, delete, pay, enter a password, or nothing special. Nothing leaves the Mac. Simple word rules stand in when it does not answer in time, and buttons such as Send or Delete always ask. On a slower Mac, turn it off in Settings > Safety.
- **Esc twice stops everything.** Press it twice within one second; held keys are released. `--live` refuses to start if it cannot listen for this.
- **Your input wins.** In the CLI and in the app's Drive and Dry-run modes, moving the mouse or typing stops the agent. In Background mode you keep working in other apps while it acts, and Esc twice still stops it. With a gamepad, head pointer or other assistive pointer, set Settings > Safety > Pointer tolerance to Assistive: pointer drift no longer counts as taking over, while a deliberate move, a click or a key still does.
- **Passwords stay out.** Password and secure field values are never read or sent.
- **No telemetry.** Timing logs stay on your machine under `runs/`. Frames go only to the model providers you choose; use a local model if that is not acceptable.
- **MCP stays local.** HTTP binds to `127.0.0.1` and requires a bearer token. Anyone with the token can use the same brain and see screen images. Share it only with trusted clients.

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## FAQ

**Do I need an API key?** Not to try it: the Demo model is scripted and runs offline, and a local model through Ollama needs no key. For real work, one OpenRouter key gives you most models; OpenAI, Anthropic and Gemini keys work directly.

**Where do my keys go?** The app keeps them in your login Keychain and passes the ones the brain needs (your model's key, the Live model's key, and OpenAI's for voice) to the brain it starts, as environment variables of that one process. A brain you start yourself, and the command line, read your environment instead. Keys are never written to files or logs, and provider errors that echo a key back are scrubbed before they are shown or logged.

**My Ollama-compatible endpoint requires a Bearer key.** Set `OLLAMA_API_KEY` in the environment of the process that starts the brain, and the gateway's URL in the brain's config (`~/.config/colleo/config.toml`):

```toml
[base_urls]
ollama = "http://127.0.0.1:12345/v1"
```

Replace the example URL with your gateway URL; for a gateway on another host, use HTTPS. The key goes only to that address, and `openai-compatible:<model>` keeps its own `OPENAI_COMPATIBLE_API_KEY`. To read the key from another variable, name it under `[keys]`, for example `ollama = "OPENAI_COMPATIBLE_API_KEY"`. The brain Colleo.app starts gets only the keys saved in the app, which has no Ollama key field yet: use a brain you start yourself and turn off "Start the brain automatically" in Settings > Brain.

**What leaves my Mac?** Your whole screen while Colleo runs (or one app's windows in Private mode), your voice while you hold the talk shortcut (⌃Space by default) or while Live is on, and the text of the app you are using, sent to the providers you picked. See [What leaves your computer](#what-leaves-your-computer). There is no telemetry. Pick a local model if nothing should leave the machine.

**Will it take over my mouse?** Only in Drive mode, which you have to allow in Settings. Dry-run posts nothing, and Background acts in your apps while your pointer stays put. Esc twice stops everything in every mode.

**What does `network (cache write failed)` mean in `colleo models`?** The list is fresh, but Colleo could not save it for offline use. Check that the `catalog` folder under your configured `data_dir` is writable, then retry with `--refresh`.

**Do I need Xcode?** No. The Command Line Tools build and test everything.

**The app says it cannot find its brain.** Run `make app` in the Colleo folder (it records where the brain lives), then click Retry. `make doctor` explains anything else that is missing.

**Windows or Linux?** Yes, in preview. Next to the Mac app, v0.9.1 ships a Windows installer (an MSI, not signed yet; Windows 10 or later, [what works](clients/windows/README.md#the-app)) and a Linux AppImage (X11 and Wayland), on the [releases page](https://github.com/chengmatt416/colleo/releases/latest). On both, nothing is captured or sent before you agree to the services named. Both still need more testing on real machines, so expect rough edges and please report what you find.

<a id="intel-mac"></a>**Intel Mac?** Not supported, and not tested; Colleo says so plainly instead of failing. `Colleo-macOS.dmg` is built for Apple silicon only. A source install (`make app`) stops at the `cryptography` package: since version 49 it ships no ready-made wheel for Intel Macs, so pip builds it, which needs a Rust toolchain and OpenSSL 3 (macOS only has LibreSSL). Colleo does not pin an older `cryptography` because those versions have known security advisories. To try anyway, at your own risk: install Rust with [rustup](https://rustup.rs) and OpenSSL 3 (for example Homebrew's `openssl@3` formula), then run `export OPENSSL_DIR="$(brew --prefix openssl@3)"` and `make app` (the [cryptography install docs](https://cryptography.io/en/latest/installation/#building-cryptography-on-macos) have the details). Other parts may still not work on an Intel Mac.

## Roadmap

- Signed and notarized app downloads, so you do not need to build the app yourself.
- MCP server: more tools and remote brains.
- More providers and decision backends.
- Published latency benchmarks across models.

## Contributing

Pull requests are welcome. Tests run offline with no network and no real input. Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup and the rules that keep this safe to run on people's machines.

**How we review contributions.** Every change is reviewed by the maintainer before it lands. Since 15 December 2026, outside pull requests are not merged as they are: we port the change into our own tree with its tests, name the pull request in the commit and add its author as a co-author. Nothing lands unless `make ci` passes (every test offline, secret scan, dependency audit, workflow policy). The safety gate still asks before sends, deletes, purchases, payments and credentials, and no answer means no. Details in [CONTRIBUTING.md](CONTRIBUTING.md#how-we-review-contributions).

```bash
make test                     # Python tests, then Swift tests (CI runs the same on macOS)
```

## License

MIT. See [LICENSE](LICENSE).

Colleo is based on the open-source project [Freefall](https://github.com/walidboulanouar/freefall) (MIT). It is a separate project, not made or endorsed by the Freefall contributors.

The optional browser plugin is a separate download: the unmodified [Ardia](https://github.com/ardia-browser/ardia) browser (GPL-3.0), which Colleo starts as a program of its own, and a control program built from [Ardia plugins](https://github.com/ardia-browser/plugins) (Apache 2.0) with the changes in [browser/colleo.patch](browser/colleo.patch); see [browser/NOTICE](browser/NOTICE). Colleo is not made or endorsed by the makers of Ardia.

The optional pointer lane talks to [Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) by Steelman Labs, whose model and [server code](https://github.com/Steelman-Labs/dexter) are licensed under Apache 2.0. Neither is bundled; you run the server yourself.
