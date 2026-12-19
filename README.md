# JARVIS AI

A local desktop assistant: a FastAPI server, a browser UI with a 3D hologram
head and speech, an optional native Windows shell, local chat history in
SQLite, and a small set of constrained computer actions that ask for
confirmation before they run.

Built and designed by **Omar Waled**.

![The JARVIS AI web interface](docs/screenshots/ui-idle.jpg)

The head is built from primitives and turns red while listening:

![The head in its listening state](docs/screenshots/head-listening.jpg)

## What it does

| Area | Behaviour |
| --- | --- |
| Chat | Gemini answers in Arabic or English, streamed as it is written, with the last 12 messages of the conversation as context |
| Conversations | Several saved threads in SQLite: new chat, switch, rename by first message, delete |
| Voice | Browser Web Speech API for recognition, `speechSynthesis` for replies |
| Hologram | A rigged 3D robot head (Three.js + glTF) drawn as a blue hologram: wireframe skin, orbiting particles, floor ring and scanlines. It turns, tilts and breathes, and turns red while listening. `?view=body` shows the whole robot |
| Who built it | Asked who made, built or developed it, JARVIS names **Omar Waled**, with or without a key |
| Deterministic commands | "افتح يوتيوب", "ابحث عن ...", "open example.com" work **without** an API key |
| Local tools | Open an allowlisted app, list a folder, read a small text file, save a note |
| Tool calling | Gemini picks tools through the function-calling API, not a JSON prompt, and each call shows as a line in the transcript |
| Memory | `remember` stores a fact in SQLite and every later prompt carries the most recent ones |
| History | Every message is stored locally in `jarvis_history.db`; one click clears it |
| Desktop shell | Optional PySide6 window that serves the same app on a random loopback port |

## Requirements

- Windows 10/11 for the local computer actions (`open_app`, folder listing, notes).
  Chat, the UI, and the web commands also run on macOS and Linux.
- Python 3.11 – 3.13.
- A Gemini API key and an internet connection for AI chat and free-form tool
  routing. The deterministic commands, the UI and the local tools work without one.

## Quick start (Windows)

```
setup_windows.bat        :: creates .venv and installs requirements.txt
```

Then either put your key in `.env` (`GEMINI_API_KEY=...`, see `.env.example`) or
paste it in the app's **Settings** page, which stores it in the OS credential
store instead of a file.

```
run_web.bat              :: browser version on http://127.0.0.1:8000
run_windows.bat          :: native window (needs requirements-desktop.txt)
```

## Quick start (macOS / Linux)

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
echo "GEMINI_API_KEY=your-key" > .env
.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

On a Linux box without a Secret Service backend, `keyring` is unavailable, so the
Settings page refuses to store a key and tells you to use `.env` instead. That is
deliberate: the app never writes a secret into a plain file it manages itself.

## Running a public demo safely

`JARVIS_DEMO_MODE=1` turns the app into a read-only demo: the tools that act on
the machine (`open_app`, `save_note`, `list_folder`, `read_text`) are refused with
an explanation, while chat, the deterministic commands and opening websites keep
working. It exists because those tools run on whatever machine serves the page, so
a hosted copy must never be allowed to run them. The repo ships no hosting config;
this is the switch you need if you ever put it online.

```
JARVIS_DEMO_MODE=1 JARVIS_RATE_LIMIT=40 uvicorn server:app --host 127.0.0.1 --port 8000
```

`JARVIS_RATE_LIMIT` caps API requests per IP per minute (off by default). A CI
workflow runs the test suite on every push to `main`.

## How it is put together

```
server.py               FastAPI app: pages, chat, streaming, conversations, actions, keys
agent_tools.py          the constrained tools and every guard they rely on
desktop.py              optional PySide6 shell (pip install -r requirements-desktop.txt)
web/index.html          the UI shell
web/app.js              chat, voice loop, settings, command routing
web/hologram.js         the Three.js hologram: model loading, materials, idle rig, particles
web/models/             RobotExpressive.glb, the rigged robot head (CC0, see attribution)
identity.py             the deterministic "who made you" answer
web/style.css           layout and theme
tests/                  pytest suite for the tools, the HTTP surface and the phases
.github/workflows/      CI: pytest on every push
```

Request flow for a typed or spoken message (all of it recorded in the current
conversation):

1. `/api/action` — deterministic patterns. Known sites, allowlisted apps (with a
   confirmation), `ابحث عن ...`, or a typed public domain. No model involved, and
   it answers with no key set.
2. `/api/agent/stream` — one model call with the function schema attached. Text
   arrives as server-sent events while it is written; if the model calls a tool
   the server runs it, emits a `tool` event, then asks for one more turn to word
   the result. A tool that needs the user's approval stops the stream with a
   `confirm` event and the page posts back to `/api/agent`.
3. `/api/agent` (no streaming) returns the same answer in one piece for scripts.
   `/api/chat` and `/api/chat/stream` answer a plain question without tools.

## The tools and their limits

| Tool | What it can do | Guard |
| --- | --- | --- |
| `search_web` | Build a Google search URL | Opens in a new tab; the server does not fetch it |
| `open_website` | Open a public HTTPS URL | https only; no credentials, no ports, no loopback, private, link-local or reserved addresses, no single-label hosts |
| `open_app` | Launch one of 8 allowlisted programs | Name must be in `APPS`; argv is a fixed list; `shell=False`; confirmation first; Windows only |
| `list_folder` | List up to 40 entries | Path resolved against `$HOME`; anything outside it is refused |
| `read_text` | Read up to 100 KB | Same path rule, plus an extension allowlist; `.env` and key files are not readable |
| `save_note` | Write a `.txt` note | Confirmation first; fixed folder (`Documents/JARVIS_Notes`), generated filename |
| `remember` | Store a fact in SQLite | 500 characters, listed and deletable from `/api/memories` |

There is no shell, no arbitrary code execution, no delete, and no upload. Every
endpoint that acts is reachable only on loopback, and the server rejects requests
whose `Host` header is not a loopback name, which blocks DNS-rebinding tricks.

## What was verified, and what was not

Verified on a Linux machine:

- `pytest`: 138 tests covering every tool, the allowlist, path traversal (including
  a symlink escape), the private-address blocklist, the confirmation flow, the
  no-key failure paths, the Host-header guard, the "who made you" answer in both
  languages, the streaming endpoints, conversation scoping, the demo guard, the
  rate limit, function-call execution, the confirmation hand-off and memory.
- The web UI in headless Chrome: page load, layout at 1440×900 and 390×844, the
  Three.js head rendering and staying centred at both widths, the idle, listening
  and speaking colour states, chat with no key (a clean Arabic message, not a
  stack trace), "مين اللي عملك؟" answered with Omar Waled without a key, a quick
  command opening a site, an app command asking for confirmation, and the
  settings dialog saving and testing a key.

Not verified here, and needs the owner's machine:

- A real Gemini key and therefore a real answer, real tool selection by the model,
  and a real speech reply. The function-calling path is tested against a fake
  client that returns the same shape the SDK does, which proves the wiring, not
  the model's judgement.
- Launching Windows programs: the launch path is unit-tested with a stubbed
  `subprocess.Popen`, never on real Windows.
- The PySide6 desktop shell (not installed in this environment).
- Microphone speech recognition: headless Chrome has no microphone, so the
  recognition and text-to-speech paths are untested end to end.

## Known limitations

- The hologram loads Three.js from a CDN, so the first paint needs internet; without
  it the page shows a static glyph instead of the head. The model itself ships with
  the repo (`web/models/RobotExpressive.glb`), so the head does not depend on a CDN.
- Only the head is framed by default. `?view=body` shows the full robot, which is a
  good look on a wide screen and a small one on a phone.
- The installed-app (PWA) shell is registered and caches the page for offline
  reloads, but chat and tools still need the local server running.
- Browser speech recognition works best in Chrome or Edge, may stop on its own,
  and is not reliable inside Qt WebEngine.
- The top navigation items (Chat, Apps, Analysis, Tools) are decorative labels;
  the left sidebar and the right panel are the working controls.
- `open_app` depends on the program being on `PATH`; VS Code in particular needs
  the `code` command installed.
- Chat history is one local SQLite file with no encryption, and the conversation
  list is capped at the 50 most recent threads.

## License and attribution

Created & Developed by **Omar Waled**. © 2026 Omar Waled. All rights reserved.
Third-party services and libraries keep their own licenses.

The 3D model in `web/models/RobotExpressive.glb` is not mine:

- **RobotExpressive** by Tomás Laulhé (Quaternius), released under **CC0 1.0**
  (public domain). Facial expression morph targets and the glTF conversion are by
  Don McCurdy, from the three.js examples repository:
  https://github.com/mrdoob/three.js/tree/dev/examples/models/gltf/RobotExpressive
- The hologram materials, wireframe overlay, idle rig, particles and framing in
  `web/hologram.js` are original work for this project.

Three.js is loaded from a CDN under the MIT license.
