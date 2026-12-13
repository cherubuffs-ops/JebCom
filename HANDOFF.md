# JebCom developer notes

How JebCom is put together, why it is built that way, how to run and test it, and what is known to be rough. The user-facing description is in [`README.md`](README.md); the original product spec is [`PLAN.md`](PLAN.md) (its body still says "Kerbal CapCom" and package `capcom`; read those as JebCom and `jebcom`).

Status: **v0.1.0.** Everything in the README is built, except Phase 6 of the plan (the optional autopilot), which was deliberately left out. 287 tests pass. The app has been run end to end in mock mode and flown in live KSP 1.12.5.

## Ground rules

- **kRPC is read-only.** Nothing in the code touches `control`, `auto_pilot`, staging, throttle or targets. Any autopilot would be a new, opt-in feature (see "Ideas").
- **kRPC 0.8.0 API only:** `krpc.connect(name="JebCom", address=..., port=50000)`. Never pass `rpc_port` or `stream_port` (that is the 0.7 API; 50001 is WebSockets now). Never invent an attribute: check <https://krpc.github.io/krpc/0.8.0/python.html>. When a live number disagrees with KSP, run `tools/krpc_probe.py` and fix from data.
- **Voice and audio stay on the CPU:** Kokoro ONNX with the CPU `onnxruntime`, at most 4 threads. No torch, no `pedalboard` (GPL), no GPU wheels. The official PyTorch `kokoro` package is deliberately not used: it selects CUDA when available, which would compete with KSP for video memory.
- **The AI never sees raw telemetry and never has the last word on a number.** It gets an event, a factual caption and a few rounded numbers; every reply is validated against that data.
- **No official KSP art, logos, Kerbal likenesses or game/mod sounds.** All radio noise is generated in code.
- Never commit API keys, `config.yaml`, `voices/`, `data/`, `missions/` or `.venv/`.

## Run and test

| Task | Command |
|---|---|
| One-time setup | `setup.bat` (installs uv if missing, makes `.venv` on a uv-managed Python 3.12, installs `requirements.txt`, downloads the Kokoro and Piper models into `voices\`, copies `config.example.yaml` to `config.yaml`) |
| Run | `run.bat` (browser opens http://127.0.0.1:7865) |
| Dev server by hand | `.\.venv\Scripts\python.exe -m uvicorn jebcom.app:app --host 127.0.0.1 --port 7899` (use another port if `run.bat` is already running; restart after any Python change) |
| Tests | `.\.venv\Scripts\python.exe -m pytest -q` |
| kRPC connection check | `.\.venv\Scripts\python.exe tools\krpc_ping.py` |
| Diagnose a wrong live number | `.\.venv\Scripts\python.exe tools\krpc_probe.py` (read-only: raw vs displayed stage, speed in both frames, altitude candidates, every decouple stage's fuel) |
| Regenerate mock fixtures | `.\.venv\Scripts\python.exe tools\make_fixtures.py` (also validates every row) |
| Install a package | `$env:PATH="$env:USERPROFILE\.local\bin;$env:PATH"; uv pip install --python .venv\Scripts\python.exe <pkg>` |

Python 3.12 is required: `librosa` 1.0.1 needs 3.12 or newer and `kokoro-onnx` needs below 3.14. The setup script uses uv so the system Python is never touched. Test `.bat` files with `cmd /c`, and never put parentheses in `echo` text inside a batch `if (...)` block (that once broke `run.bat` silently).

Tests include real Kokoro, Piper and Windows-voice synthesis; they skip themselves when the model files are missing. A test server started for manual checks should use a spare port and a temporary copy of `config.yaml` (the dashboard writes settings back to it).

## Architecture

```
kRPC (or mock fixture) -> telemetry.py  Telemetry snapshots, ~10 Hz  ------------------------+
                          context.py    mission briefing, every ~2 s (crew, ship, target...)  |
                                                                                              v
   events.py  EventDetector (core flight events)  +  ambient.py  AmbientDetector (extra events, chatter)
        |   (one MissionMonitor: the in-memory mission log; entries carry rev, callout, fast)
        v
   callouts.py  CalloutRunner -> CalloutService (OpenAI-compatible client, spend cap, validation)
        v                                              debrief.py  FlightStats, DebriefManager, generate()
   tts.py  Speaker (queue, babble) <- VoiceRenderer (engines, sentence gaps) <- radio.py (radio effect, Kerbal pitch, babble)
        v
   winsound  (WAV in data/audio)                        app.py  FastAPI + /ws (10 Hz JSON) -> web/ dashboard
```

The detector loop runs on the server (`app.event_loop`, one asyncio task), whether or not a browser is open. Slow work (AI calls, voice synthesis, debrief) happens on background threads so the 10 Hz loop never waits.

### File map

```
PLAN.md, README.md, HANDOFF.md   spec, user docs, these notes
setup.bat / run.bat              one-click setup and launch
requirements.txt                 krpc==0.8.0, kokoro-onnx==0.6.1, onnxruntime (CPU), librosa, piper-tts, openai, fastapi, uvicorn, websockets, pyttsx3, ...
config.example.yaml              committed defaults; config.yaml is the gitignored real copy
pronunciations.yaml, lore.yaml   editable at run time (re-read when the file changes)
jebcom/telemetry.py              Telemetry dataclass, MockAdapter, KrpcAdapter (collector thread), TelemetrySource
jebcom/context.py                MissionContext, read_context (read-only kRPC), mock_context, briefing_lines
jebcom/events.py                 EventConfig, EventDetector, MissionMonitor (log, vessel following)
jebcom/ambient.py                AmbientDetector: pad intro, targets, worlds, milestones, power, g, crew, science, approach, impact, chatter
jebcom/stale.py                  latency awareness: is_fast, stale_proof, FAST_NOTE
jebcom/lore.py                   Lore: part and world notes from lore.yaml
jebcom/prices.py                 price table, rates_for, SpendLedger
jebcom/callouts.py               providers, personas, prompt, validation, CalloutService, Transcript, CalloutRunner
jebcom/radio.py                  radio effect, Kerbal pitch shift, babble and chirps (numpy, scipy, librosa)
jebcom/tts.py                    engines (Kokoro, Piper, SAPI, AllTalk), SynthManager, Pronunciations, VoiceRenderer, Speaker
jebcom/debrief.py                FlightStats, packet, template and AI debrief, MissionStore, DebriefManager, DebriefRunner
jebcom/app.py                    FastAPI app, settings endpoints, /ws, event loop
web/                             index.html, style.css, app.js, fonts (Exo 2, Share Tech Mono + OFL texts)
fixtures/                        mock_launch.json (400 s orbital launch), mock_crash.json (113 s)
tools/                           krpc_ping.py, krpc_probe.py, make_fixtures.py
tests/                           pytest suite (telemetry, kRPC adapter with fakes, events, ambient, callouts, variety, prices, radio, tts, context, debrief, awareness, vessels)
```

`Telemetry` fields (identical from mock and kRPC): `t, vessel_name, situation, body, mean_altitude, surface_altitude, speed, horizontal_speed, vertical_speed, g_force, dynamic_pressure (Pa), atmosphere_density, apoapsis_altitude, periapsis_altitude (both above sea level), atmosphere_depth, throttle, current_stage, available_thrust, liquid_fuel_pct (liquid plus solid), stage_fuels, pitch, heading, roll, angular_speed (rad/s)`. `situation` is one of `pre_launch, flying, sub_orbital, orbiting, escaping, landed, splashed, docked`. Fixtures are validated against these fields (unknown or missing fields are rejected), so adding a field means regenerating them. Mock time is seconds from the start; kRPC time is universal time.

The mock launch: pad until t=5 s, `situation` leaves `pre_launch` at t=6, max-Q near t=45 s (24.5 kPa at about 5.2 km), staging at t=70 and 266, first engine cutoff at t=150, burn 268 to 325 s, orbit at about t=320. The crash fixture cuts the engine at t=45 and hits the ground at t=112.5. The mock briefing (`mock_context`) is a two-person crew on "Mock Rocket I".

## kRPC findings (these cost real debugging time)

1. **Protocol 2, one TCP connection.** Pin `krpc==0.8.0`. Streams start when added (`conn.add_stream(getattr, obj, "attr")`, `.rate = 10`). A daemon thread reads them; once a second it calls `conn.krpc.get_status()` (raises if the connection died, which triggers a reconnect loop) and re-checks the active vessel and its body. Streams are rebuilt when the vessel or body changes, and fuel/altitude streams whenever `current_stage` changes.
2. **Speeds read 0 in the default frame.** `vessel.flight()` uses the vessel's own surface frame, which moves with the ship. Speed, horizontal and vertical speed come from `vessel.flight(vessel.orbit.body.reference_frame)`; the rest (altitude, g, Q, attitude) use the default.
3. **Fuel is liquid plus solid.** `SolidFuel` is a separate resource; reading only `LiquidFuel` showed 0% for booster stages. Oxidizer is skipped (it tracks liquid fuel). The field name `liquid_fuel_pct` is historical.
4. **Per-stage fuel** iterates `vessel.decouple_stages` (`.number`, `.resources(cumulative=False)`). Stages already dropped disappear from the live list; the mock keeps them at 0%. Never assume a fixed set of stages.
5. **Stage numbers are off by one.** kRPC's `control.current_stage` read one higher than KSP's counter, so `Telemetry.current_stage = max(raw - 1, 0)`.
6. **Altitude follows the root part.** `Flight.mean_altitude` is the centre of mass; KSP's altimeter follows the command pod, about 11 m higher when upright. Altitude is `|root.position(body frame)| - body radius`, falling back to `mean_altitude`.
7. **Angular velocity can throw** a NullReferenceException on a real vessel, so it is read separately and the tumble data is optional.
8. **Docs-verified read-only attributes** used for the briefing: `Vessel.name/type/mass/dry_mass/bounding_box/parts.all/parts.engines/parts.experiments/stages/crew/crew_count/crew_capacity/launch_site/biome/met/max_thrust/resources/delta_v_ready/delta_v/position`, `Part.title`, `Experiment.title/has_data`, `CrewMember.*` (name, trait, gender, experience_level, courage, stupidity, badass, veteran, career_log), `CelestialBody.*`, `SpaceCenter.game_mode/target_body/target_vessel`. `delta_v` is only read when `delta_v_ready` is true. kRPC has no part description or manufacturer, hence `lore.yaml`. Each field is read in its own try/except, so a missing attribute costs one field. Part titles are re-read only when the part count changes.
9. **The adapter reports None** briefly on read errors; the detector only calls the vessel lost after 20 None feeds in a row (about 2 s).

## Event detection (`events.py`, `ambient.py`)

- Pure Python, no kRPC import, fully unit-tested on both fixtures and hand-built snapshots. Thresholds live in `EventConfig` and can be overridden in `config.yaml` under `events:`; unknown keys are logged and ignored.
- **Core events:** `liftoff, max_q, staging, meco, seco, low_fuel, orbit_achieved, leaving_atmosphere, reentry, tumble, crash, flight_over`. MECO is the first engine cutoff and SECO the second (later ones are not announced); a thrust gap within 3 s of staging is not a cutoff. Orbit means periapsis above the atmosphere (70 km fallback) for 3 s, never apoapsis alone. Atmosphere crossings have 250 m of hysteresis. Crash is a touchdown at 12 m/s or more (or 10 g) in the last five snapshots, or the vessel disappearing while flying or sub-orbital; soft touchdown or splashdown is `flight_over`. After either the detector stays quiet until a new launch.
- **Joining mid-flight** announces nothing that already happened. **A new launch** (time goes backwards, or the situation returns to `pre_launch` after a flight) resets the detector and clears the log.
- **Rate limits:** same type at most every 3 s (low fuel 20 s, tumble 10 s); liftoff, max-Q, MECO, orbit fire once per flight. Low fuel uses the current stage's entry in `stage_fuels` (else the vessel total), once per stage.
- **Ambient events:** `pad_intro, target_set/changed/cleared, soi_change, altitude_milestone, apoapsis_clear, low_power, high_g, crew_change, docked, escape, science_data, science_cleared, close_approach, impact_imminent`, plus idle `chatter`.
- **Following the right vessel.** The flight remembers the name of the vessel at liftoff (`primary_name`). Snapshots of another vessel (a discarded stage that KSP made active; seen in a real reentry, where a landed piece of debris was read as the ship crashing) are ignored by the detector, the ambient layer and the debrief stats. A different vessel is adopted only after 30 snapshots of flying and never if it is debris, or empty after a crewed flight. When the original name returns, or a same-name position jump is seen, the detector re-baselines silently. A revert or return to the pad stays a new launch. If it misbehaves, look for "Following ... instead of ..." in `data/jebcom.log`.
- **Idle chatter** needs a working AI and is only spoken if the AI wrote a good line (the dry caption is never read out). It is gated on calm moments (no burn, spin, hard g, fast climb or fall in the air, crash approach, or docking approach), every subject has a cool-down and a per-flight limit, and `lore.yaml` lines are told once each.
- **Crash awareness:** `impact_imminent` fires once when the ship is flying or sub-orbital, periapsis is below 0, vertical speed is at most -100 m/s and the ground is within 2,500 m. While it holds, only impact, g-load and crew-change lines are allowed and chatter is off; it clears below 40 m/s of descent.
- **Latency awareness (`stale.py`).** Each log entry is marked `fast` when |vertical speed| is at least 100 m/s, throttle at least 0.05, spin at least 1 rad/s or g at least 3. For fast entries the AI prompt, the number check and the spoken fallback use a stale-proof version of the caption (what just happened, no current altitude, speed or fuel). A fast line waiting more than 20 s (in the AI queue or the voice queue) is dropped. The log keeps the full caption.
- **When a flight ends** (`crash` or `flight_over`), `CalloutRunner.drop_waiting` discards queued and in-flight older calls and `Speaker.clear` cuts the voice, before the end line is submitted.

## Callouts (`callouts.py`, `prices.py`)

- **Flow:** the detector logs the factual caption instantly. `CalloutRunner.submit` queues the event (at most 4 waiting; older ones become `skipped`); one worker calls `CalloutService.call` in a thread and attaches the result to the entry. Statuses: `pending`, `ok`, `discarded` (the reply failed validation; billed, not shown), `error`, `skipped`, and four "do not call" reasons (`no_key`, `offline`, `cap`, `unpriced`) that the UI hides because a banner covers them. Speech never waits on the AI: whatever is final is spoken (the AI line if `ok`, otherwise the caption).
- **Validation (`validate_line`):** every digit and spelled-out number must match the data to the precision written ("25" is fine for 24.5); km and m (and m/s, km/s) rewrites are allowed for keys ending `_km`, `_m`, `_ms`; a number must match data of the same kind as its unit (kPa, distance, speed, mass, percent), so "31 kPa" cannot be excused by a 31 m length; capitalised names in mid-sentence must come from the caption, briefing or numbers (short forms like "Jeb" are fine) or be ordinary radio talk; spoken decimals are rejected on purpose. Known limit: it cannot catch an invented fact with no number or capitalised name.
- **Prompt:** system prompt plus persona; the user message holds the event, caption, numbers, the briefing (real facts), the captions of the last five events, the AI's own last six lines (to avoid repeating them), and a random style nudge. Fast events get a note and a plain nudge. Mission notes appear in 20% of calls and never on fast events.
- **Providers** (`callouts.PROVIDERS`): deepseek (default, `deepseek-flash`), gemini, openai, xai, anthropic, lmstudio, ollama, custom. Base URLs are each provider's OpenAI-compatible endpoint. The model names for December 2026 come from the original plan and have not all been verified with live keys. Official `openai` client, `max_retries=0`, timeout `llm.timeout_s` (default 6 s, 2 to 60), `max_tokens` 120 (OpenAI uses `max_completion_tokens`, and a 400 about the parameter name is retried once with the other). `temperature` is not sent. xAI-only `reasoning_effort` goes through `extra_body`; billing uses `max(completion_tokens, total_tokens - prompt_tokens)` because thinking tokens may be reported outside `completion_tokens`.
- **Prices and cap:** the default table and `rates_for` (exact, then longest-key match; never a short id stealing a longer one) were copied from the author's other project, DistillStudio, checked early December 2026. Unknown cloud models are never priced at $0 and are not called until a price is entered. Local providers are free. Before each cloud call the worst case (prompt characters / 4 tokens in, the maximum out) must fit under the cap; afterwards the real usage is billed (worst case if the provider reports none). The total is saved in `data/spend.json`.
- **Keys** live per provider in `config.yaml` under `llm.api_keys` and are only sent to their own provider's URL (`llm.base_url` is used by the `custom` provider only). The API never returns a key; UI errors use fixed friendly sentences because provider error text can echo part of a key, and the log redacts it.
- **Transcript:** every event and radio line is appended as JSON lines to `data/missions/<timestamp>_flight.jsonl` (one file per flight).
- **Banners:** no key or local server down ("voice of mission control is offline"), cap reached, unpriced model, last error, and a VRAM warning when a local model is selected while kRPC is connected.

## Voice (`tts.py`, `radio.py`)

- **Engines:** Kokoro (CPU) then Piper (CPU, `PiperVoice.load(..., use_cuda=False)`) then Windows SAPI via pyttsx3, plus optional AllTalk (only if something answers on port 7851; untested). `SynthManager` remembers a plain-language reason when an engine cannot start and falls back down the chain. Kokoro refuses to start unless `session.get_providers()` is exactly `['CPUExecutionProvider']`, and it logs the providers and thread count at startup. Default voice `bm_george`, speed 0.9, `lang` derived from the voice (`b*` is en-gb).
- **Sentence gaps are ours:** each sentence is synthesised separately and joined with exact silence (350 ms after `.` or `?`, 500 ms after `!`, 500 ms before a countdown number, none after the last sentence). Kokoro's own `sentence_pause` is set to 0 so gaps are not stacked.
- **Pronunciations** (`pronunciations.yaml`) are applied to the spoken text only, whole words, any case, longest match first, in one pass. Respellings are tuned by ear.
- **Radio effect:** a 40 ms decaying-noise squelch, a 3rd-order Butterworth band-pass (300 to 3000 Hz), band-limited hiss and a few crackle pops (**Static** slider), then a 2525 Hz Quindar-style beep; output capped at 0.95. It runs on the final audio, so it applies to every engine.
- **Kerbal mode:** `librosa.effects.pitch_shift` (+4 semitones by default, duration preserved). Babble is made-up syllables spoken by the current engine, sped up 1.45 to 1.7x, with synthesised chirps. A real callout cuts babble immediately and babble never starts while one is waiting. Mute empties the queue and silences everything.
- **Playback:** `winsound.PlaySound` on a small WAV in `data/audio/`. Callouts are spoken one at a time; at most 3 wait (oldest dropped). `Speaker.say(text, max_wait_s)` drops a line that waited too long; `Speaker.clear()` cuts everything.

## Debrief (`debrief.py`)

- **Ending a flight:** a `flight_over` event, a `crash` event, a `crew_change` where nobody is left (not for EVA, not for a partial loss), a stable orbit (an `orbit_achieved` event seen this flight, situation `orbiting`, periapsis above the atmosphere, held `events.debrief_orbit_hold_s` = 60 s), or the End flight button. One debrief per flight; the manager resets when the log epoch changes (new launch, mock restart).
- **Crew fate is only claimed when it is known.** After a hard impact the manager waits about 5 s. If the vessel snapshot was missing for at least 10 of those snapshots the crew status is unknown ("Rocket destroyed"); a crew count that dropped to 0 is lost; partly dropped is partial; otherwise survived. In real KSP a hard crash usually destroys the vessel, so "survived" is mostly a mock-mode result.
- **Stats are tracked in code** (`FlightStats`), never by the AI: max altitude, speed, g, Max Q (with its altitude), max apoapsis, last apoapsis and periapsis (used as the orbit only if `orbit_achieved` happened), last fuel percent and delta-v, flight time, crew. `build_packet` rounds every number the way it will be spoken and omits what is unknown.
- **AI debrief:** JSON `{"verdict", "text"}` (verdict 2 to 6 words, text 3 to 5 sentences, 45 to 80 words), sent through `CalloutService.raw_call` (same key, price table, cap and billing as callouts; 600 max tokens, at least a 20 s timeout) and validated with the callout checks (verdict at most 8 words, text 40 to 110 words, at most 8 numbers). One retry with the rejection reason, then the template. Both calls are billed and the cost is shown.
- **Plain debrief:** `template_debrief` / `template_verdict` build it from the packet alone; a test checks it passes the same fact check and lasts 20 to 40 s (estimated at 2.3 words per second plus 0.35 s per sentence gap). Verdicts include "Textbook ascent", "Orbit achieved", "Safe return", "Orbit and back", "X survived, the rocket did not", "Rocket destroyed", "Crew lost", "Vessel lost", "Flight ended early".
- **Saving:** `missions/<date>_<time>_<vessel>.json` (packet, debrief, whole log with radio lines) plus a readable `.md`. `MissionStore.get` accepts only ids made of letters, digits, `_` and `-`; damaged files are skipped in the list.
- **API:** `GET /api/debriefs`, `GET /api/debriefs/<id>`, `POST /api/debrief/end`, `POST /api/debrief/replay`; `/ws` carries a `debrief` field only when it changes.

## Dashboard and API

- Plain HTML, CSS and JavaScript, no build step; gunmetal panels, KSP-like orange and green, fonts bundled offline. Text from the server is always set with `textContent`, never `innerHTML`.
- `/ws` sends `{status, telemetry, events, log_epoch, llm, voice, context}` at 10 Hz (`events` holds entries that are new or changed since the client's last `rev`; a new `log_epoch` clears the log) and `debrief` when it changes. Settings endpoints: `/api/settings`, `/api/llm` (and `/models`, `/reset_spend`), `/api/voice` (and `/test`), `/api/notes`, `/api/mock/restart`, `/api/reconnect`. Every value is range-checked.
- The server sends `Cache-Control: no-cache` so an old `app.js` is never served from cache; the page retries until the server answers (`run.bat` opens the browser immediately) and reloads its settings when the websocket reconnects.
- Default bind is `127.0.0.1:7865`.

## Known issues and rough edges

- **Thresholds are untested ranges:** the crash speed (12 m/s), the tumble rate, "impact imminent" (100 m/s within 2,500 m), the "fast" limits, and the chatter timing were chosen without much live data. Tune them under `events:` or in `stale.py`.
- **Provider details unverified live:** base URLs, `max_tokens` handling, `GET /models` and the December 2026 model names were written from the providers' documentation and tested against fakes and a few live calls (xAI). If a call fails, read `data/jebcom.log` and the dashboard banner, then check the provider's docs.
- **Which decouple stage is "burning"** is a heuristic; low fuel may fire at an odd moment (it falls back to the vessel total if no entry matches `current_stage`).
- **Airless worlds:** orbit uses the 70 km fallback when a body reports no atmosphere depth, so a low Mun orbit is not announced and not detected for the debrief (use End flight).
- **Vessel switching** is only handled for discarded stages and a capsule that becomes a new vessel; docking and undocking may confuse the stats. A Kerbal going EVA is not handled.
- **Science:** `science_cleared` cannot tell sent from dumped from reset. Science done after landing is not reported because a landing ends the flight. Burns only silence chatter; there are no burn-specific callouts.
- **Lore** is short: kRPC cannot read part descriptions or manufacturers, so `lore.yaml` is written by hand and only holds facts that were checked against the KSP part lists.
- **Latency:** a spoken line is several seconds old when you hear it. Fast moments avoid numbers for that reason, but the log is real time.
- A radio line that arrives after you switch provider or model is billed to the model that was called. The spend cap's worst-case reserve is rough (4 characters per token). There is no per-flight spend history.
- The volume is whatever Windows' default device is set to. Loudness is not normalised between callouts. The Windows voice goes through pyttsx3, which writes a temporary WAV per sentence (about 1 s each).
- No favicon (a harmless 404). No `web/screenshot.png`.
- `PLAN.md` mentions `data/missions/` for debriefs; they are in the top-level `missions/` folder instead (the older JSONL transcript is still in `data/missions/`).

## Ideas

- **Autopilot (Phase 6 of PLAN.md, not built):** a simple gravity-turn launch following the official kRPC "Launch into Orbit" tutorial, behind a hard-to-enable toggle plus a confirmation, with an Abort button (throttle 0, SAS hold, stop the loop), never against a real connection from mock mode. This is the only part of the plan that may write to the game, so it would have to be opt-in and clearly separate from the read-only core.
- Burn-specific awareness (interplanetary burns, circularisation progress), docking-port alignment callouts, and science transmission detection.
- A real part and manufacturer database for `lore.yaml`, and pronunciation tuning for more worlds.
