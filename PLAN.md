<!-- NOTE (added when saved into the repo): the project was renamed. Wherever this prompt says 'Kerbal CapCom', 'KerbalCapCom' or the package 'capcom', use 'JebCom' and 'jebcom'. That is the ONLY change from the original prompt. Everything below is the original text, unmodified. -->

# Build Kerbal CapCom, an AI flight director for Kerbal Space Program

You are writing a Windows desktop app for a user who is not a programmer. Do the work in small phases. After each phase, STOP, tell the user exactly how to test it in plain language, and wait for them to say it worked before starting the next phase. Do not skip ahead. Do not invent features that are not in this prompt.

Suggested working name: **Kerbal CapCom** (repo/folder: `KerbalCapCom`, Python package: `capcom`). Informal nickname: CapCom, the NASA radio voice that talks to the crew. Alternate if the user prefers something shorter: **FlightCall**. Use Kerbal CapCom unless the user already picked the other name. Do not use the bare name "CapCom" as the GitHub repo name — that collides with the video-game company and buries search results.

## What the app does

During a Kerbal Space Program 1 flight, the app reads live telemetry from the kRPC mod. A rules layer (plain Python, no LLM) detects events such as liftoff, max-Q, staging, MECO, low fuel, orbit achieved, a tumble, or a crash. A **cheap cloud model** (with a pasted API key and a DistillStudio-style dollar cap) turns each event into a short NASA-style radio callout in a chosen persona (calm flight director, or panicking intern). A local LM Studio or Ollama model stays an option. The callout is spoken aloud with **Kokoro running on the CPU**, through a radio-style effect (band-pass, light static, squelch click, Quindar-style end beep). An optional **Kerbal mode** pitches the voice up and adds Chatterer-style procedural radio babble between calls. A browser dashboard, inspired by KSP's flight-director / navball chrome (not using any official assets), shows live numbers plus a running mission log. After the flight, the app writes a debrief.

This is the same kind of app as DistillStudio: Python, a venv, `setup.bat` / `run.bat`, and a local web UI that opens in the browser. Target machine: Windows 10/11, an NVIDIA **RTX 5070 Ti (16 GB)**. KSP with the user's 4K texture mods already uses about **13 GB of that 16 GB VRAM**, so the default LLM is cloud-side and all TTS stays on the CPU. LM Studio and Ollama are installed and remain optional. KSP is the Steam edition of **KSP 1** (currently 1.12.5). Do not target KSP 2.

## Verified facts (kRPC checked December 5, 2026; voice, fonts, and this revision checked December 6, 2026)

Use these. If a library has moved on when you implement this, check the official docs and tell the user what changed. Do not silently invent an API.

### kRPC (the KSP mod and Python client)

- Official docs (use the **0.8.0** docs, not random blog posts or the 0.7.0 pages): https://krpc.github.io/krpc/0.8.0/getting-started.html
- Python client guide: https://krpc.github.io/krpc/0.8.0/python.html
- Changelog: https://krpc.github.io/krpc/0.8.0/changelog.html
- GitHub: https://github.com/krpc/krpc
- Releases: https://github.com/krpc/krpc/releases
- SpaceDock: https://spacedock.info/mod/69/kRPC
- CurseForge: https://www.curseforge.com/kerbal/ksp-mods/krpc-control-the-game-using-c-c-java-lua-python
- PyPI client: https://pypi.org/project/krpc/0.8.0/  — install with `pip install krpc==0.8.0`. Requires **Python 3.10+** and `protobuf>=7.36.2`.
- Latest game-mod release is **kRPC v0.8.0** (released November 20, 2026). It supports **KSP 1.12.5 only** (that version is both the minimum and the maximum). Steam's KSP 1 is still 1.12.5, which was the final KSP 1 patch, so this is fine today. If KSP 1 ever updates past 1.12.5, kRPC may break — mention that in the README.
- Install the game mod with **CKAN** (search for `kRPC`), or unzip the release and copy the `GameData` folder into the KSP folder (`C:\Program Files (x86)\Steam\steamapps\common\Kerbal Space Program` on a typical Steam install).
- In KSP, load a save. The kRPC server window appears. Default servers: **"Protobuf over TCP/IP" on port 50000**, and a **WebSockets** server on port 50001 (for the JavaScript client, not for Python). Servers auto-start and auto-accept clients by default. The toolbar kRPC button turns green while a server is running.
- **Breaking change in 0.8.0 — this will bite you if you copy old tutorials:**
  - Protocol version 2. Older Python clients cannot connect. Pin `krpc==0.8.0`.
  - Each client uses **one TCP connection**. `stream_port` was removed. Connect with `krpc.connect(name="Kerbal CapCom", address="127.0.0.1", port=50000)`.
  - **Do not** pass `rpc_port=50000, stream_port=50001`. That is the 0.7 API. In 0.8.0, port 50001 is WebSockets, not the stream port.
  - Streams start when they are added. `Stream.start` was removed.
- Official connect-and-print example:

```python
import krpc
conn = krpc.connect(name="Hello World")
vessel = conn.space_center.active_vessel
print(vessel.name)
print(conn.krpc.get_status().version)
flight = vessel.flight()
print(flight.mean_altitude)
```

- Official stream pattern (from the 0.8.0 Python guide and the launch tutorial). Set a rate so the server is not slammed:

```python
altitude = conn.add_stream(getattr, vessel.flight(), "mean_altitude")
altitude.rate = 10  # at most 10 updates per second
print(altitude())
```

- Official "Launch into Orbit" tutorial, which Phase 6 must follow rather than inventing an autopilot: https://krpc.github.io/krpc/0.8.0/tutorials/launch-into-orbit.html
- Telemetry fields you will actually use (confirm on the official pages if anything looks off):
  - Flight: https://krpc.github.io/krpc/0.8.0/python/api/space-center/flight.html — `mean_altitude`, `surface_altitude`, `speed`, `horizontal_speed`, `vertical_speed`, `g_force`, `dynamic_pressure` (Pascals, this is Q for max-Q), `atmosphere_density`.
  - Orbit: `vessel.orbit.apoapsis_altitude` and `periapsis_altitude` are **altitude above sea level, in meters**. Plain `apoapsis` / `periapsis` are radii from the body's center — do not use those in callouts or you will report numbers that look ~600 km too high around Kerbin.
  - Vessel: `name`, `situation` (`VesselSituation`: `pre_launch`, `flying`, `sub_orbital`, `orbiting`, `escaping`, `landed`, `splashed`, `docked`), `available_thrust`.
  - Control: `vessel.control.throttle` (0–1), `vessel.control.current_stage`, `vessel.control.activate_next_stage()` (Phase 6 only), `vessel.control.sas`, `vessel.auto_pilot`.
  - Resources: `vessel.resources.amount("LiquidFuel")` and `.max("LiquidFuel")`. Also `Oxidizer`, `MonoPropellant`, `ElectricCharge` as relevant. For *current stage* fuel, follow the 0.8.0 launch tutorial (`decouple_stage_at` / stage resources). Do not copy the older `resources_in_decouple_stage` name unless the 0.8.0 docs still use it.
  - Atmosphere cutoff for a circular-orbit check: `vessel.orbit.body.atmosphere_depth` (Kerbin is 70,000 m). A stable orbit means `periapsis_altitude` is above that, not merely that `situation` became `orbiting`.
- If you need a property that is not listed here (angular velocity for a tumble, engine thrust, pitch, etc.), look it up in the 0.8.0 SpaceCenter docs. If you cannot find it, skip that event and say so. **Never invent a kRPC attribute.**

### KSP 2, and other games

- **Do not support KSP 2.** kRPC2 was a proof of concept and is archived because KSP 2 was abandoned: https://github.com/krpc/krpc2
- There is a newer third-party bridge called OrbitDeck Bridge that talks to KSP 1 and KSP 2 Redux over a WebSocket, but it is not the stack for this app.
- kRPC also has a separate build for **Kitten Space Agency** (kRPC for KSA). That is a different game and a different API (`conn.ksa`, not `conn.space_center`). Out of scope. Do not mix the two.

### Fallback telemetry mod (do not use it unless kRPC fails)

- Telemachus Reborn is still maintained (v1.12.0, June 2026): https://github.com/TeaGuild/Telemachus-1 — HTTP telemetry, installable via CKAN as `TelemachusReborn`. It is a reasonable backup for a read-only dashboard, but it is worse for autopilot and has no official Python RPC client. **Build on kRPC.** Mention Telemachus in the README as a "not used, but it exists" note only.

### LLM: cloud-first, with a dollar cap (like DistillStudio)

The user's KSP install with 4K texture mods already uses about 13 GB of 16 GB VRAM. A second local model on the same GPU will stutter or crash the game. **The default is therefore a cheap cloud model**, using an API key the user pastes in Settings and a hard dollar cap. Local LM Studio / Ollama is an opt-in alternative, not the default.

- Use the official `openai` Python library against the provider's OpenAI-compatible base URL (OpenAI, DeepSeek, Google Gemini, xAI, Anthropic, etc. — whatever the user picks). Discover models from `GET /v1/models` when the provider supports it, and always allow a text box for the model ID.
- **Recommended cheap defaults** (offer these as presets). Do not invent prices. Copy the default price table from DistillStudio if that repo is on the machine or at https://github.com/cherubuffs-ops/DistillStudio — look for `DEFAULT_PRICE_TABLE` / `rates_for` in `budget.py` (or the current equivalent). Those numbers were checked against official provider pages on December 5, 2026. If you cannot open that table, seed the same short-context USD-per-1M-token rates below (input / output), which came from that DistillStudio update, and still tell the user to confirm them:
  - `deepseek-flash`: 0.30 / 1.20 (DeepSeek peak cache-miss; off-peak is cheaper) — https://api-docs.deepseek.com/quick_start/pricing/
  - `gemini-3.5-flash-lite`: 0.30 / 2.50 — https://ai.google.dev/gemini-api/docs/pricing
  - `gpt-6-luna`: 0.10 / 0.50 — https://developers.openai.com/api/docs/pricing
- Copy the rest of DistillStudio's default rows too (other OpenAI, Anthropic, Gemini, DeepSeek, xAI, Mistral, Qwen, Kimi models) so a user who pastes a different key is not billed as $0. Matching must use exact or longest-key match, never a short ID stealing a longer one (`gpt-4o` must not match `gpt-4o-mini`).
- **Unknown cloud models are never priced at $0.** If the name is not in the table, refuse to call it until the user enters a price, same as DistillStudio.
- Default preset: one of those three cheap models (for example `deepseek-flash` or `gpt-6-luna`). The user pastes the matching API key. Keys live only in the gitignored config. Never commit a key, never log a key, never send a key anywhere but the chosen provider.
- **Spend cap:** a Settings field, default something small and visible (for example $1.00 or $2.00). Track input and output tokens from each call, price them with the table, and show spent / remaining on the dashboard. When the cap would be exceeded, do not call the LLM; keep logging factual captions, show a clear "spend cap reached" banner, and optionally still speak the factual caption. Local models cost $0.
- Include the DistillStudio disclaimer in Settings and the README: default prices are reference values from about early December 2026; providers change prices; the user is responsible for checking the provider's pricing page and entering the correct prices; the spend cap is only as accurate as those numbers.
- **Local option (LM Studio / Ollama):**
  - LM Studio: `http://127.0.0.1:1234/v1` — https://lmstudio.ai/docs/developer/openai-compat
  - Ollama: `http://127.0.0.1:11434/v1` — https://docs.ollama.com/api/openai-compatibility
  ```python
  from openai import OpenAI
  client = OpenAI(base_url="http://127.0.0.1:1234/v1", api_key="lm-studio")
  # or base_url="http://127.0.0.1:11434/v1", api_key="ollama"
  ```
  - A **small 1.5B–3B instruct model is enough**, because the app already passes real numbers and only asks for a short radio line. Ideally the user can point it at a KSP-topic model trained in DistillStudio, if that model is loaded in LM Studio or Ollama. Do not suggest loading a 7B+ local model while KSP is running.
  - **VRAM warning:** if the user selects a local provider while KSP appears to be running (kRPC is connected, or a KSP process is visible), show a persistent, plain-language warning on the dashboard: KSP with 4K textures already uses about 13 of 16 GB of VRAM; a local model may stutter or crash the game; prefer the cloud default, or a tiny 1.5–3B model. Do not block them — warn them.
- If no key is entered and no local server is up, the dashboard and event log must still work. Show a clear "voice of mission control is offline — events are still being logged" banner, plus a prompt to paste a key or start a local server. Do not crash. The app must not require a key to open the dashboard or to use mock mode.

### Text-to-speech (default: Kokoro on CPU)

Default engine: **Kokoro, forced onto the CPU**, so it does not touch the 5070 Ti while KSP is using ~13 GB of VRAM. Do not install GPU wheels (`onnxruntime-gpu`, CUDA PyTorch, `kokoro-onnx[gpu]`). Do not call CUDA.

Use the **ONNX CPU package**, not the official PyTorch `kokoro` package, as the default. The official `kokoro` package (https://pypi.org/project/kokoro/ , v0.9.4, https://github.com/hexgrad/kokoro) pulls PyTorch and **auto-selects CUDA when it is available** (`KPipeline(..., device='cpu')` is required to stay on CPU). That is a VRAM trap on this machine. Mention it in HANDOFF only.

**Default stack (verified December 6, 2026):**

- Package: `kokoro-onnx` on PyPI, latest checked version **0.6.1** — https://pypi.org/project/kokoro-onnx/
- Official repo and docs: https://github.com/thewh1teagle/kokoro-onnx
- Official example: https://github.com/thewh1teagle/kokoro-onnx/blob/main/examples/save.py
- License: package MIT, model Apache 2.0. Python **>=3.10,<3.14**.
- CPU path: depends on the CPU `onnxruntime` wheel (not `onnxruntime-gpu`). With only CPU onnxruntime installed, providers resolve to `CPUExecutionProvider` — https://github.com/thewh1teagle/kokoro-onnx (session / `resolve_providers`). Pin `onnxruntime` (CPU) in requirements; never add the `[gpu]` extra.
- `setup.bat` downloads the official model files into gitignored `voices/` from the `model-files-v1.1` release (https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1):
  - `kokoro-v1.0.onnx` (or the smaller `kokoro-v1.0.fp16.onnx`, which the release says is called the same way)
  - `voices-v1.0.bin`
  Official example URLs:
  - https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx
  - https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin
- Official Python API (do not invent methods):

```python
import soundfile as sf
from kokoro_onnx import Kokoro

kokoro = Kokoro("voices/kokoro-v1.0.onnx", "voices/voices-v1.0.bin")
samples, sample_rate = kokoro.create(
    "Hello. This audio generated by kokoro!",
    voice="af_sarah",
    speed=1.0,
    lang="en-us",
)
sf.write("out.wav", samples, sample_rate)
```

- Default voice: a clear English voice from the official list, such as `af_sarah` or `am_adam` (see https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). Make the voice selectable in Settings.
- `kokoro-onnx` depends on `espeakng-loader`. If phonemizer still cannot find eSpeak on Windows, tell the user (in the README and in a plain error) to install the eSpeak NG MSI from https://github.com/espeak-ng/espeak-ng/releases and, if needed, set `PHONEMIZER_ESPEAK_LIBRARY` to `C:\Program Files\eSpeak NG\libespeak-ng.dll`. Do not fail silently.
- After synthesis, run the radio (and optional Kerbal) effects in `radio.py` (see below), then play the result. `winsound.PlaySound` is fine for a WAV; `sounddevice` is also acceptable. **Queue all playback.** Real callouts always win: if babble is playing when a callout arrives, cut the babble immediately and play the callout. Callouts never overlap each other.
- Fallbacks, in this order, behind a Settings dropdown:
  1. **Kokoro ONNX on CPU** (default)
  2. **Piper on CPU** — package `piper-tts`, latest checked **1.9.0** (December 3, 2026): https://pypi.org/project/piper-tts/ — API: https://github.com/OHF-Voice/piper1-gpl/blob/master/docs/API_PYTHON.md — `from piper_tts import PiperVoice` (`import piper` is deprecated). `setup.bat` may also download `en_US-lessac-medium` as a fallback voice. Do **not** pass `use_cuda=True`.
  3. **Windows SAPI** via `pyttsx3` — always available, no model file. Use this automatically if Kokoro and Piper models are missing.
  4. Optional: **AllTalk** if it is already running. OpenAI-compatible speech endpoint: `POST http://127.0.0.1:7851/v1/audio/speech` — https://github.com/erew123/alltalk_tts/wiki/API-%E2%80%90-OpenAI-V1-Speech-Compatible-Endpoint. Probe it; if it is not running, disable the option with a plain message. Not a required install.

The radio effect and Kerbal-mode pitch/babble must also run on Piper, SAPI, and AllTalk output, not only on Kokoro.

### Radio effect (always available, on by default)

Implemented in `radio.py` with **numpy + scipy DSP, generated in code**. No WAV samples from the internet, no game audio, no copied files.

On by default, with a toggle to turn it off (dry voice). A **static amount** slider (0–100) in Settings / on the dashboard.

Each spoken callout, when the effect is on, should be processed in this order:

1. **Squelch / click** at the start — a short (roughly 20–60 ms) procedurally generated click or decaying noise burst, like a radio opening.
2. **Band-pass "radio" EQ** on the speech — a Butterworth (or similar) band-pass with `scipy.signal` (for example 300–3000 Hz, 2–4 poles, `butter` + `sosfilt`). Do not invent a scipy API; check https://docs.scipy.org/doc/scipy/reference/signal.html.
3. **Light static / crackle under the speech** — band-limited noise mixed under the voice at the slider level. Occasional short crackle impulses are fine if they stay behind the words.
4. **Quindar-style beep at the end** — a short procedurally generated sine beep after the words (classic Quindar tones were about 2475–2525 Hz and ~0.25 s; a brief, clean "style of" beep is enough). Generate it with numpy; do not ship a beep file.

Unit-test the DSP on a short synthetic tone: output length is sensible, it is not silent, and it stays in range (no clipping blow-ups).

### Kerbal mode (toggle, off by default)

A dashboard toggle: **Kerbal mode**. When on:

- **Pitch the real callouts up about 3–5 semitones without speeding them up.** Default 4 semitones, with a **pitch slider** (for example 0–8 semitones). Use a real pitch shifter that preserves duration, not a resample-only chipmunk on the callouts.
  - **Recommended library:** `librosa.effects.pitch_shift` (ISC license). Official docs: https://librosa.org/doc/latest/api/generated/librosa.effects.pitch_shift.html — "Shift the pitch of a waveform by n_steps steps." The return has the same length as the input (`util.fix_length`). Example: `y_shift = librosa.effects.pitch_shift(y, sr=sr, n_steps=4)`. Latest checked version **librosa 1.0.1** (November 12, 2026) requires **Python >= 3.12**: https://pypi.org/project/librosa/ — https://github.com/librosa/librosa
  - **Do not use `pedalboard` as a dependency.** Spotify Pedalboard's `PitchShift` does preserve duration (https://spotify.github.io/pedalboard/reference/pedalboard.html#pedalboard.PitchShift, v0.9.26), but Pedalboard is GPLv3 and its pitch shifter uses the Rubber Band library (GPL-2-or-later): https://spotify.github.io/pedalboard/license.html — that would force this whole app under GPL. Mention it in HANDOFF only.
- **Chatterer-mod-style radio babble between callouts**, all generated procedurally. **Do not copy, rip, or bundle any sound files from the Chatterer mod or from KSP.** Inspired by, not taken from.
  - Short gibberish syllables: have Kokoro (or the current TTS engine) speak random nonsense syllable strings (for example "ba kee lod jah ven mer" — not English words, not fake telemetry numbers). Pitch these **even higher** than the callouts and **faster** (for babble, a resample / playback-rate change or `time_stretch` plus a larger pitch shift is what we want; chipmunk is correct here).
  - Synthesized chirps and beeps (numpy sines, sweeps, short noise hits), also procedurally generated.
  - Random timing (for example a babble or chirp every few seconds, jittered), **only when no callout is playing or queued.** If a real callout starts, **cut babble immediately**. Real callouts always stay understandable. Mute silences babble too.
  - A **babble frequency** slider (off / rare / occasional / chatty).

Kerbal mode is cosmetic. It must not change the event detector, the LLM prompt, or the numbers in the log.

### Visual design — KSP-inspired, not official assets

Put this into the CSS and dashboard from Phase 1. Do not ship a generic dark Bootstrap page and "skin it later."

- **Look:** dark gunmetal / riveted-panel flight-director console. Accents in KSP-like **orange** and **green** (SAS / navball energy). Recessed readouts, thin borders, a slightly instrumental feel. It should feel like a mission-control / IVA instrument panel, not a marketing site.
- **Instruments (Phase 1 can be simplified, but the layout should already be there):**
  - A **navball-style attitude gauge** (a spherical / ball attitude indicator with a horizon and heading). Drive it from kRPC attitude / pitch / heading / roll when those documented fields are available; in mock mode, animate from the fixture. This is an original drawing in CSS/canvas, not a screenshot or texture from the game.
  - A **vertical staging stack** (boxes stacked like the in-game stage list: current stage highlighted, fuel bars if you have the numbers).
  - An **altimeter tape** like the in-game one (a vertical scrolling tape of altitude numbers, not just a static digit).
- **Fonts (bundle them in the repo, offline, with license files; do not depend on a Google Fonts CDN):**
  - UI and headings: **Exo 2**, designed by Natanael Gama, licensed under the **SIL Open Font License 1.1**. https://fonts.google.com/specimen/Exo+2 — license text: https://github.com/google/fonts/blob/main/ofl/exo2/OFL.txt
  - Numeric tapes and monospaced readouts: **Share Tech Mono**, licensed under the **SIL Open Font License 1.1**. https://fonts.google.com/specimen/Share+Tech+Mono — license text: https://github.com/google/fonts/blob/main/ofl/sharetechmono/OFL.txt
  - Keep the OFL text next to the font files (for example `web/fonts/OFL-Exo2.txt` and `web/fonts/OFL-ShareTechMono.txt`). Do not rename the reserved font names in a modified copy in a way that violates the OFL.
- **Hard rules — no official art:**
  - No official KSP logo, no Squad / Private Division / Take-Two marks.
  - No Kerbal character art, no Jeb/Bill/Bob likenesses, no copied portraits.
  - No game textures, meshes, sounds, or other assets extracted from the KSP install or from mods (including Chatterer).
  - This is **"inspired by"** the game's instrument language, drawn from scratch.
- The README must include a short **fan-project disclaimer**: Kerbal CapCom is a fan project, not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark.

## Architecture — non-negotiable design rules

1. **The LLM never reads raw telemetry every tick.** A collector thread (or asyncio task) reads kRPC streams at about 5–10 Hz into a `Telemetry` snapshot. A pure-Python **event detector** compares snapshots and emits typed events. Only those events, plus a compact bag of relevant numbers, go to the LLM. If the LLM is slow, events still appear instantly in the log as a one-line factual caption ("Staging, 42 km, stage 3"), and the spoken/LLM line may follow a second later.
2. **Rate-limit events.** The same event type must not fire more than once every N seconds (defaults: low-fuel 20s, tumble 10s, generic 3s). Liftoff, max-Q, MECO, and orbit-achieved fire once per flight unless the situation clearly resets (new launch). Keep a small queue; drop or coalesce extras rather than stacking a monologue.
3. **Callouts are short and grounded.** The LLM gets the event name, the persona, and a JSON payload of real numbers (already rounded). The system prompt must say: one or two sentences, radio style, 8–20 words preferred, never invent a number that was not in the payload, never invent a mission fact, American English, no markdown, no emoji. If the model includes a number that was not provided, discard that line and speak the factual caption instead.
4. **Mock telemetry mode is required from Phase 1 onward.** If KSP is not running, or the user turns on Mock mode in Settings, the app plays a scripted Kerbin launch (JSON fixture in `fixtures/mock_launch.json`) in real time or at 2x speed, and the rest of the app behaves as if kRPC were connected. This is how the user tests without launching a rocket. The mock must emit the same `Telemetry` object the kRPC adapter emits.
5. **Autopilot is Phase 6 only, off by default, behind a toggle that is visually hard to enable by accident.** Until then, the app is listen-only. It must never touch `control`, `auto_pilot`, or staging unless that toggle is on and a confirmation has been clicked.
6. **Cloud-first for the LLM, local-CPU for voice.** The default path is a cheap cloud model with an API key and a dollar cap. Local LM Studio / Ollama is optional (small 1.5–3B, plus a VRAM warning if KSP is running). TTS, radio DSP, and Kerbal-mode effects always run on the CPU. The dashboard, event log, mock mode, and factual captions must work with no API key and no local LLM. Never send telemetry or callouts to the cloud unless the user has chosen a cloud provider and pasted a key.

## Tech stack and project layout

- **Python 3.12** (required intersection: `kokoro-onnx` supports `>=3.10,<3.14`, and `librosa` 1.0.1 requires `>=3.12`). Detect with `py -3.12`. If 3.12 is missing, stop with a plain message that Python 3.12 is required, and a link to https://www.python.org/downloads/windows/. Do not silently use 3.11 or 3.14.
- Web app: FastAPI + uvicorn, a single-page local UI (plain HTML/CSS/JS is fine; no React/Next/build step unless you have a strong reason, and if you add one you must still have one-click `run.bat`). Live updates over WebSocket (preferred) or Server-Sent Events.
- Default bind: `127.0.0.1:7865` (do not steal DistillStudio's 7861). `run.bat` opens the browser to `http://127.0.0.1:7865`.
- Config file: `config.yaml` (or `config.json`) for host/port, mock mode, persona, LLM provider/base URL/model, API key location, spend cap, price table, TTS engine, radio on/off, static amount, Kerbal mode, pitch, babble frequency, event rate limits, autopilot off. A `config.example.yaml` is committed; the real config (and any key) is gitignored. Never commit API keys.
- Suggested layout:

```
KerbalCapCom/
  setup.bat
  run.bat
  requirements.txt
  README.md
  HANDOFF.md
  config.example.yaml
  capcom/
    __init__.py          # __version__ = "0.1.0"
    app.py               # FastAPI entry
    telemetry.py         # Telemetry dataclass + kRPC adapter + mock adapter
    events.py            # pure event detector, unit-testable with no kRPC
    callouts.py          # LLM prompt + validation + spend cap
    prices.py            # DistillStudio-sourced price table + rates_for
    tts.py               # Kokoro CPU default / Piper / SAPI / optional AllTalk
    radio.py             # radio EQ, static, squelch, Quindar beep, Kerbal pitch + babble
    debrief.py
    autopilot.py         # Phase 6 only; unused until enabled
  web/                   # static dashboard
  fixtures/mock_launch.json
  tests/                 # pytest for events.py and callout validation, using the mock fixture
  web/fonts/             # Exo 2 + Share Tech Mono + OFL license files
  voices/                # gitignored Kokoro / Piper models
  data/missions/         # saved logs, gitignored
```

- `setup.bat` must: find Python 3.12, create `.venv`, `pip install -r requirements.txt`, download the Kokoro ONNX model and voices (and optionally the Piper fallback voice) into `voices/`, copy `config.example.yaml` to `config.yaml` if missing, print "Setup finished. Double-click run.bat. For spoken callouts, paste a cheap-cloud API key in Settings (or start a small local model). Start KSP with kRPC when you want a live flight."
- `run.bat` must: use `.venv`, start uvicorn, open the browser. If setup was not run, say so and exit.
- Pin versions in `requirements.txt`: `krpc==0.8.0`, `kokoro-onnx==0.6.1` (or the current compatible release), CPU `onnxruntime` (not `onnxruntime-gpu`), `soundfile`, `numpy`, `scipy`, `librosa>=1.0.1`, `piper-tts>=1.9.0`, `openai`, `fastapi`, `uvicorn`, `pyttsx3`, `pyyaml`, `pytest`. Do not add `torch`, `pedalboard`, or GPU extras.
- Windows-friendly paths only. No bash-only scripts as the main path.

## Guardrails (must follow)

- Do not invent kRPC, Kokoro, Piper, librosa, scipy, OpenAI, FastAPI, or Windows APIs. If you are unsure, open the official docs linked in this prompt, or stop and ask. Old Stack Overflow and pre-0.8 kRPC tutorials are untrustworthy on ports and connect() arguments.
- Do not "fix" a missing attribute by guessing a similar name.
- Do not invent API prices. Copy DistillStudio's table, or the December 5, 2026 rates listed above. Unknown cloud models are never $0.
- Do not enable autopilot, staging, or throttle control before Phase 6, and not without the toggle plus a confirm button.
- Do not send the LLM a raw telemetry tick stream.
- Do not require a cloud key to open the dashboard, run mock mode, or log events. Do require a key (or a running local server) only for LLM-written callouts.
- Do not put Kokoro, Piper, or onnxruntime on CUDA / GPU. No `onnxruntime-gpu`, no `kokoro-onnx[gpu]`, no official PyTorch `kokoro` as the default, no `device='cuda'`.
- Do not add PyTorch, `pedalboard` (GPL), CUDA wheels, Electron, or a bundled browser without a reason written in HANDOFF and the user's OK.
- Do not copy KSP or mod assets: no official logo, no Kerbal character art, no game textures, no Chatterer (or other mod) sound files. All radio noise, beeps, and babble are generated in code.
- Do not write a 2,000-line God file. Keep modules as in the layout above.
- Do not skip the "stop and tell me how to test this" checkpoint after a phase.
- If something fails, print a plain-language error that tells the user what to check (Is KSP in flight? Is the kRPC TCP/IP server green on port 50000? Is an API key pasted, or is a local server started? Did setup download the Kokoro model?). Never dump a raw stack trace as the only message. Log the traceback to a file in `data/`.
- Ask before deleting files. Do not force-push or rewrite git history.
- No telemetry, keys, voice models, or mission logs in git.

## The dashboard (Phase 1 lays out the chrome; later phases fill it)

Follow the **Visual design** section above. This is a gunmetal flight-director console with KSP-inspired orange and green accents, Exo 2 / Share Tech Mono, a navball-style attitude gauge, a vertical staging stack, and an altimeter tape. Original artwork only.

- Connection badge: Mock / Connected to kRPC (version) / Disconnected, with a Reconnect button and a Mock-mode toggle.
- Vessel name, situation, body.
- The gauges plus numeric readouts: altitude (km, with sensible units), apoapsis, periapsis, speed, vertical speed, throttle, current stage, G-force, dynamic pressure (kPa), liquid fuel remaining in percent.
- A scrolling mission log / transcript (timestamp, event, factual caption, spoken callout). A mute button. A persona dropdown (Calm Flight Director / Panicking Intern).
- LLM status: provider, model, spent / cap (cloud), or "offline". A field to paste an API key (shown as dots after save). When a local model is selected and KSP / kRPC is running, the VRAM warning is visible.
- TTS / radio controls: engine, radio-effect toggle (on by default), **static amount** slider, **Kerbal mode** toggle, **pitch** slider, **babble frequency** slider.
- After Phase 5: a Debrief button / end-of-flight panel.
- After Phase 6: a clearly isolated, default-off Autopilot panel with a kill switch (throttle to 0, SAS hold, stop the script).

## Personas

Ship two. Keep the system prompt tight.

- **Calm Flight Director** — Gene Kranz energy: short, steady, procedural. "Houston, we show max-Q at 12 kPa, 8.4 kilometers. Looking good."
- **Panicking Intern** — still accurate, but anxious and slightly too much information. Still must not invent numbers. Still one or two sentences.

A third persona can wait.

## Events the rules layer should detect (Phase 2)

Implement these with thresholds in config, and unit tests against the mock fixture plus a few hand-written snapshot pairs:

- **Liftoff** — situation leaves `pre_launch`, or altitude starts rising with throttle > 0 and vertical speed > 1 m/s.
- **Max-Q** — `dynamic_pressure` peaked and has fallen about 10% off the peak, once per ascent, only in atmosphere.
- **Staging** — `current_stage` decreases, or a sudden fuel-capacity drop consistent with a decouple.
- **MECO / engines cut off** — `available_thrust` or throttle goes to ~0 after a powered ascent, and the vessel is not landed.
- **Low fuel** — current-stage liquid fuel (or the resource the current engines burn) drops below 10% (configurable), rate-limited.
- **Orbit achieved** — `periapsis_altitude` rises above `atmosphere_depth` (or 70 km on Kerbin if atmosphere_depth is unavailable) and stays there briefly. Do not celebrate a sub-orbital `apoapsis` that is over 70 km while periapsis is still in the atmosphere.
- **Tumble / anomaly** — high angular rate (look up the official angular-velocity or rotation-rate field; if you cannot find a documented one, skip and note it). Optional: unexpected g-force spike.
- **Crash / flight over** — vessel is destroyed, or situation becomes `landed` / `splashed` with a hard impact, or the kRPC vessel object disappears mid-flight.
- Optional but nice if the fields are documented: "go for launch" on the pad with throttle armed, "leaving atmosphere" when above `atmosphere_depth`, "reentry" when coming back in with rising Q.

Every event has: `type`, `ut` or local timestamp, `caption` (factual, no LLM), and `numbers` (the JSON payload for the LLM).

---

# Phase 0 — Install kRPC and prove the connection

Build the repo skeleton (`setup.bat`, `run.bat`, `requirements.txt`, package folder, README stub), plus a script `tools/krpc_ping.py` (also runnable from a "Test kRPC connection" button later).

The script must:

1. Connect with `krpc.connect(name="Kerbal CapCom", address="127.0.0.1", port=50000)`.
2. Print the kRPC server version, the active vessel name, situation, and `mean_altitude` once per second for 10 seconds (or until Ctrl+C).
3. On failure, print a plain checklist: Is KSP running? Are you in a flight scene (on the pad counts)? Is the kRPC window showing a green TCP/IP server on port 50000? Did you install kRPC 0.8.0 and `pip install krpc==0.8.0`? An old client cannot talk to a 0.8 server.

Do not start the web UI in this phase beyond a stub if you need it for later.

**STOP and tell the user how to test this:**

1. Install kRPC in KSP with CKAN (search `kRPC`) or by copying `GameData` from the 0.8.0 zip. Details are in `setup_notes.md` if it exists, otherwise summarize in your report.
2. Launch KSP, load a save, put a ship on the pad or in flight. Confirm the kRPC window is up and the TCP/IP server is green on port 50000.
3. Double-click `setup.bat`, then run `.\.venv\Scripts\python.exe tools\krpc_ping.py`.
4. The user should see the vessel name and a changing (or at least sensible) altitude. If the ship is sitting on the pad, altitude will be nearly constant — that still counts.
5. Wait for the user to confirm before Phase 1.

---

# Phase 1 — Telemetry dashboard + mock mode

- Implement the `Telemetry` snapshot and two adapters: kRPC (using streams at ~10 Hz for the fields listed above) and Mock (replay `fixtures/mock_launch.json`).
- The mock fixture is a full Kerbin ascent: pad, liftoff, max-Q, a staging event, MECO, and a circular-ish orbit, with realistic numbers, at about 1 sample every 0.2–0.5 s of mission time. Include a second short fixture or a trailing segment for a crash so later phases can test that path. Include attitude (pitch / heading / roll) in the fixture so the navball can move.
- FastAPI app + dashboard in the KSP-inspired design language (gunmetal panels, orange/green accents, bundled Exo 2 and Share Tech Mono, navball-style gauge, vertical staging stack, altimeter tape). Settings: mock vs kRPC, kRPC host/port, refresh is automatic. Gauges may be simple in this phase, but the layout and look must already be there — not a generic page.
- If kRPC disconnects mid-flight, show Disconnected and try to reconnect without killing the UI.
- Unit test: loading the mock fixture produces a sequence of valid `Telemetry` objects.

**STOP and tell the user how to test this:**

1. With KSP closed, double-click `run.bat`. The browser should open, Mock mode should be selectable (and default if kRPC is down), and the user should watch altitude, speed, and apoapsis move through a fake launch. The page should already look like a dark KSP-inspired instrument panel (navball, staging stack, altimeter tape), not a plain settings form.
2. Then start KSP, put a ship on the pad, switch the UI to kRPC, and confirm the real vessel name and altitude appear, and that the gauges follow the real ship.
3. Wait for the user to confirm before Phase 2.

---

# Phase 2 — Event detection

- Implement `events.py` with the events listed above. No LLM yet. Push each event into the mission log on the dashboard as the factual caption (e.g. "Max-Q — 12.3 kPa at 8.4 km").
- pytest coverage for each event type using the mock fixture and small synthetic snapshot pairs. All tests must pass.

**STOP and tell the user how to test this:**

1. Run the tests: `.\.venv\Scripts\python.exe -m pytest -q`.
2. Run the mock launch in the UI and confirm the log shows liftoff, max-Q, staging, MECO, and orbit (or crash) at the right-looking moments, not a flood of duplicates.
3. Optional: try a real launch in KSP and see whether staging and liftoff fire once.
4. Wait for the user to confirm before Phase 3.

---

# Phase 3 — LLM callouts (cloud default, dollar cap)

- `prices.py` + `callouts.py`: on each admitted event, call the **configured** OpenAI-compatible endpoint with the system prompt, persona, event type, caption, and numbers JSON. Timeout quickly (5–8 s). On failure, a missing key, a reached cap, or a bad number, fall back to the factual caption.
- **Default provider is a cheap cloud preset** (`deepseek-flash`, `gemini-3.5-flash-lite`, or `gpt-6-luna`), not LM Studio. Settings: provider (cloud presets + LM Studio + Ollama + custom base URL), model (presets + dropdown from `/v1/models` + a text box), API key, spend cap, price table (editable, with the December 2026 disclaimer), persona. Persist in the gitignored config.
- Show the spoken/LLM line in the log under the caption, which model produced it, and running spend vs cap.
- Keep a mission transcript in memory (and write it under `data/missions/` as JSONL as you go).
- If the user switches to LM Studio or Ollama while kRPC is connected (or KSP is running), show the VRAM warning described above.

**STOP and tell the user how to test this:**

1. With no key and no local server, run mock mode. The log should fill with factual captions, a clear "LLM offline" banner, and no crash.
2. In Settings, pick a cheap cloud preset, paste an API key, set a small cap (for example $0.10 or $1.00). Run mock mode. The user should see short radio-style lines after events, using the same numbers as the caption, and a spend total that goes up.
3. Lower the cap so the next call would exceed it (or temporarily set it just above the amount already spent) and confirm new events log captions only, with a "spend cap reached" message — no further billed calls.
4. Flip the persona and run mock again; the tone should change, the numbers should not.
5. Optional: switch to LM Studio or Ollama with a small 1.5–3B model (a DistillStudio KSP model is ideal if one is loaded). Confirm callouts still work. If KSP / kRPC is connected at the same time, confirm the VRAM warning is visible.
6. Wait for the user to confirm before Phase 4.

---

# Phase 4 — Voice, radio effect, and Kerbal mode

This is the phase for Kokoro, the radio FX, and Kerbal mode. Do not skip the radio effect or ship it "later."

- Implement `tts.py` with **Kokoro ONNX on CPU** as the default, Piper and SAPI as fallbacks, optional AllTalk, a mute button, and a playback queue. Speak the LLM line if it passed validation, otherwise the factual caption. If the Kokoro model files are missing, fall back to Piper or SAPI and tell the user how to re-run setup. Confirm (in HANDOFF or a startup log line) that onnxruntime is using `CPUExecutionProvider`, not CUDA.
- Implement `radio.py`:
  - Radio effect always available and **on by default**: squelch/click, band-pass, light static/crackle, Quindar-style end beep, all generated with numpy/scipy, no audio files. Static-amount slider. A toggle to hear the dry voice.
  - **Kerbal mode** toggle (off by default): `librosa.effects.pitch_shift` on real callouts, default +4 semitones (slider 0–8), duration preserved. Between callouts, procedural Chatterer-style babble (Kokoro/TTS speaking nonsense syllables, pitched higher and faster) plus synthesized chirps/beeps, with a babble-frequency slider and random timing. Babble never talks over a real callout; a callout cuts babble immediately. Mute silences everything. **No Chatterer or KSP sound files.**
- Unit tests: DSP on a short tone; pitch-shifted callout length matches the input (within a few samples); a simulated "babble playing + callout arrives" case stops the babble.

**STOP and tell the user how to test this:**

1. Unmute, radio effect on (the default), Kerbal mode off. Run mock mode. The user should hear a short radio-like call at liftoff, max-Q, staging, etc.: a click at the start, slightly thin/radio voice, light static, a beep at the end — and no speech pile-up.
2. Toggle the radio effect off and hear a dry, clean voice; toggle it back on. Move the static slider and confirm the noise floor changes.
3. Turn **Kerbal mode** on. Callouts should sound higher (about 3–5 semitones) but not rushed. Between calls the user should hear occasional pitched-up gibberish and little chirps/beeps. Start a mock launch and confirm babble ducks or stops the instant a real callout plays, and that the callout is still understandable. Change the pitch and babble sliders and hear the difference.
4. Mute — complete silence, including babble. Unmute again.
5. In Settings, switch to Windows SAPI (or Piper) and confirm the radio effect still applies (it will sound more robotic — that is fine).
6. Wait for the user to confirm before Phase 5.

---

# Phase 5 — Post-flight debrief

- Detect end of flight (crash, recover, disconnect after a completed orbit, or a manual "End mission / debrief" button).
- Write a debrief to the UI and to `data/missions/<timestamp>_debrief.md`: mission title (vessel + body + outcome), timeline of events, peak altitude, peak Q, peak G, whether orbit was achieved, and a short LLM summary of the transcript (same grounding rule: no invented numbers). If the LLM is offline, write the timeline without a prose summary.
- A simple list of past missions on the dashboard, clickable.

**STOP and tell the user how to test this:**

1. Run mock mode to the end (orbit and, if you included it, a crash fixture). Click debrief if it does not open on its own. Confirm the summary matches the log (same altitudes, no mystery facts).
2. Confirm a markdown or text file appeared under `data/missions/`.
3. Wait for the user to confirm before Phase 6. If the user wants to stop here, polish the README and HANDOFF and call it v0.1.0. Phase 6 is optional.

---

# Phase 6 — Optional autopilot (simple gravity-turn launch)

Only after Phase 5 is signed off.

- Follow the official tutorial: https://krpc.github.io/krpc/0.8.0/tutorials/launch-into-orbit.html — a gravity turn from about 250 m to 45 km, then circularize at a configurable target apoapsis (default 80–100 km, not a copy-paste of 150 km if the user wants a cheaper first orbit; make it configurable). Adapt stage numbers; do **not** hard-code the AeroEquus stage indices as the only path. Prefer generic rules: stage when the current stage's burnable fuel is nearly gone and `available_thrust` drops, or when the player has armed a "use next stage when thrust falls" option.
- Safety limits (hard-coded defaults, shown in the UI):
  - Autopilot is off until the user enables a toggle and clicks a "Start launch guidance" confirm button.
  - A big red **Abort** / kill switch: throttle 0, hold SAS, stop the guidance loop immediately.
  - Do not run autopilot in mock mode (or run it against a simulated vessel only, never against a real connection that is not confirmed).
  - If the vessel tumbles past a threshold, or altitude is decreasing early in ascent, abort guidance and announce it.
  - Never stage if the user has not checked "allow staging."
  - Only attempt a simple Kerbin (or current-body) gravity-turn to orbit. No docking, landing, or interplanetary burns in v1.
- Callouts should still fire during an autopilot launch.
- Document clearly in the README: this can wreck a rocket; use a cheap disposable craft first; quicksave first.

**STOP and tell the user how to test this:**

1. Quicksave on the pad with a simple two- or three-stage orbital rocket (a stock craft is fine).
2. Enable the toggle, allow staging if the user wants, click start, hands off the keyboard except for Abort.
3. Watch whether it pitches over, stages sanely, and reaches a stable orbit — or click Abort and confirm the engines cut.
4. If it fails, do not silently "tweak until it works" across twenty attempts. Stop, explain what the telemetry showed, and propose one change.

---

# README.md and HANDOFF.md

Write both, and keep them truthful as you go (update at the end of each phase, not with features you have not built).

**README.md** is for the user and for strangers who find the repo:

- One-line description, what it does, a screenshot placeholder (`web/screenshot.png`) with alt text, and a "you need" list: Windows, KSP 1.12.5 on Steam, the kRPC 0.8.0 mod (CKAN), **Python 3.12**, and (for spoken AI callouts) a cheap cloud API key with a dollar cap, or optionally a small local model in LM Studio / Ollama. The dashboard, mock mode, and factual log work without a key. Voice models are downloaded by `setup.bat` and run on the CPU.
- One-click setup: install kRPC, run `setup.bat`, run `run.bat`, paste a key (or start a small local model), start a flight. How to use mock mode first.
- The 0.8.0 port gotcha (TCP/IP on 50000; 50001 is WebSockets; old tutorials are wrong).
- kRPC supports KSP 1.12.5 only; KSP 2 is not supported.
- VRAM note: KSP with heavy texture mods can already fill most of a 16 GB card; prefer the cloud default or a 1.5–3B local model (a DistillStudio KSP model is ideal).
- Radio effect, Kerbal mode, personas, mute, spend cap, price-table disclaimer (reference rates from about early December 2026; the user is responsible for checking the provider page).
- Autopilot warning, if Phase 6 exists.
- **Fan-project disclaimer:** not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark. No official logos, Kerbal art, or game assets are used.
- Credit: built with Cursor; kRPC by djungelorm; Kokoro (hexgrad / Apache 2.0, ONNX runtime via kokoro-onnx); Piper by the Open Home Foundation; Exo 2 by Natanael Gama and Share Tech Mono under the SIL OFL 1.1.

**HANDOFF.md** is developer notes, not a second README:

- Architecture (telemetry → events → callouts → TTS → radio/Kerbal FX), and why the LLM is not on the tick loop.
- Exact library versions and doc links used, including that Kokoro is forced to CPU and why the official PyTorch `kokoro` package was not used.
- How prices were copied from DistillStudio, and how the spend cap works.
- How to run tests (events, prices, radio DSP, pitch-shift length, babble preemption).
- Known limitations and anything you guessed or deferred (for example a tumble event you skipped).
- The protocol-2 / single-port change, so a future editor does not "fix" connect() back to `stream_port`.
- The license reason for not depending on pedalboard (GPLv3 / Rubber Band).

## When you are completely done

Give the user a short report: what was built, how to run it, what you tested, anything that is unfinished, and the next thing to try in KSP. Do not claim a real KSP launch was tested if you only ran mock mode.
