# HANDOFF

Everything a brand-new chat with zero memory needs to continue JebCom. Read `PLAN.md` first (the full original spec), then this file. Update this file and commit at the end of every phase.

**Owner:** Noah. Not a coder; he pastes work into Cursor and cannot debug vague errors. Plain-language instructions only. Machine: Windows 10/11, RTX 5070 Ti 16 GB, KSP 1.12.5 (Steam) with 4K texture mods already using ~13 GB of VRAM, LM Studio and Ollama installed (optional), system Python 3.14 and 3.15 (never touch them).

**Working style:** one phase at a time. After each phase STOP, tell Noah exactly how to test it, and wait for him to say it worked. Fix only what is asked; do not rewrite files that work.

## Status

| Phase | State |
|---|---|
| 0. Skeleton + `tools/krpc_ping.py` | Done, verified by Noah. |
| 1. Telemetry dashboard + mock mode + live kRPC | Done, verified live by Noah (GUI, kRPC connection, and the live-test fixes below). |
| 2. Event detection | Done. Noah asked to move on to Phase 3 (mock launch and crash checked; a real KSP launch with the log is still untested). |
| 3. LLM callouts (cloud default, dollar cap) | **Built, tests pass, checked end to end against a fake local OpenAI-compatible server. NOT tested with a real cloud key or a real local model. Waiting for Noah to confirm.** |
| 4. Voice, radio effect, Kerbal mode | **Built, 157 tests pass, run end to end with real Kokoro on the CPU (output recorded, not played). NOT yet heard by a person: Noah must listen. Waiting for Noah to confirm.** |
| 5. Debrief | **NEXT. Not started.** See "Phase 5: what to do next". |
| 6 optional autopilot | Not started. |

Project name is **JebCom** (package `jebcom`). `PLAN.md` still says "Kerbal CapCom" / `capcom` in its body; read those as JebCom / `jebcom`. That rename is the only change from the original prompt.

## How to run and test

| Task | Command |
|---|---|
| One-time setup | Double-click `setup.bat` (installs uv if missing, makes `.venv` on a managed Python 3.12, installs packages, downloads Kokoro models into `voices\`, copies `config.example.yaml` to `config.yaml`). |
| Run the app | Double-click `run.bat`; browser opens http://127.0.0.1:7865. Keep the black window open; close it to stop. |
| Mock vs real | The "Mock mode" switch in the dashboard's Telemetry Source panel. Mock replays `fixtures/mock_launch.json` (orbital launch) or `mock_crash.json`, at 1x or 2x, with Restart. Real mode connects to kRPC at 127.0.0.1:50000 and needs KSP in a flight scene (the pad counts). Mock is the default (`mock_mode: true`). The choice is saved to `config.yaml`. |
| Tests | `.\.venv\Scripts\python.exe -m pytest -q` (157 pass; includes real Kokoro, Piper and Windows-voice synthesis, which skip themselves if the model files are missing) |
| kRPC connection check | `.\.venv\Scripts\python.exe tools\krpc_ping.py` (prints server version, vessel, altitude for 10 s; prints a checklist if it cannot connect) |
| Diagnose a wrong live number | `.\.venv\Scripts\python.exe tools\krpc_probe.py` (read-only: raw vs displayed stage, speed in both frames, three altitude candidates, every decouple stage's fuel). Compare with what KSP shows. |
| Regenerate fixtures | `.\.venv\Scripts\python.exe tools\make_fixtures.py` (also validates every row) |
| Dev server by hand | `.\.venv\Scripts\python.exe -m uvicorn jebcom.app:app --host 127.0.0.1 --port 7865`. Noah often has `run.bat` already running on 7865; test on another port (for example 7899) and stop your server afterwards. Changes to Python files need a restart of the server. |
| uv in PowerShell | `$env:PATH="$env:USERPROFILE\.local\bin;$env:PATH"` then `uv pip install --python .venv\Scripts\python.exe <pkg>` |

Always test `.bat` files with `cmd /c run.bat`, not just the Python behind them. Never put `(` or `)` in `echo` text inside a batch `if (...)` block (that once broke `run.bat` silently).

## File map

```
PLAN.md                  Full original spec. Read first.
HANDOFF.md               This file.
README.md                User-facing readme (grows each phase; keep truthful).
setup.bat / run.bat      See above.
requirements.txt         krpc==0.8.0, kokoro-onnx==0.6.1, onnxruntime (CPU only), websockets, librosa, piper-tts, openai, fastapi, uvicorn, pyttsx3, pyyaml, pytest, ... Most are unpinned; pin with uv pip freeze once stable.
config.example.yaml      Committed defaults. config.yaml is the real, gitignored copy (never commit it; it will hold the API key).
pytest.ini               pythonpath=. so tests import jebcom.
.cursor/rules/jebcom.mdc Always-on rules for every chat.
jebcom/__init__.py       __version__ = "0.1.0"
jebcom/telemetry.py      Telemetry dataclass; MockAdapter; KrpcAdapter (thread, ~10 Hz streams); helper functions build_core_streams / build_fuel_streams / read_telemetry / ksp_stage_number / percent (module-level so tests can use fake kRPC objects); TelemetrySource (owns the active adapter + connection status).
jebcom/events.py         Phase 2. EventConfig (thresholds), Event, EventDetector (pure Python, no kRPC import), MissionMonitor (one detector + the in-memory mission log, thread-safe; entries carry `rev` and `callout`).
jebcom/prices.py         Phase 3. DistillStudio price table, `rates_for`, `merge_prices`, `SpendLedger` (saved in data/spend.json).
jebcom/radio.py          Phase 4. Radio effect, Kerbal pitch, babble and chirps (numpy / scipy / librosa, no audio files).
jebcom/tts.py            Phase 4. Engines (Kokoro CPU, Piper, SAPI, AllTalk), SynthManager (fallback), Pronunciations, sentence gaps, VoiceRenderer, WinsoundOutput, Speaker (queue, babble, mute).
pronunciations.yaml      Respellings for the voice (committed, editable while running).
jebcom/callouts.py       Phase 3. PROVIDERS, personas, SYSTEM_PROMPT, number validation, LlmSettings, CalloutService (call, state, status, list_models, probe_local), Transcript (JSONL), CalloutRunner (queue + worker).
jebcom/app.py            FastAPI app. /api/settings (GET/POST), /api/reconnect, /api/mock/restart, /ws (10 Hz JSON {status, telemetry, events, log_epoch}), static files from web/. A server-side asyncio task (`event_loop`, started in `lifespan`) feeds the detector at ~10 Hz. Logs to data/jebcom.log.
web/index.html           Dashboard layout.
web/style.css            KSP-inspired look (gunmetal panels, rivets, orange/green), bundled @font-face.
web/app.js               WebSocket client, navball canvas, altimeter tape canvas, staging stack, readouts, settings controls.
web/fonts/               Exo2-Variable.ttf, ShareTechMono-Regular.ttf + OFL-Exo2.txt, OFL-ShareTechMono.txt
fixtures/mock_launch.json  801 rows, 0.5 s step, 400 s orbital launch.
fixtures/mock_crash.json   227 rows, 113 s ascent, engine cut, tumble, hard impact.
tools/krpc_ping.py       Phase 0 connection test.
tools/krpc_probe.py      Read-only live diagnostic.
tools/make_fixtures.py   Generates and validates both fixtures.
tests/test_telemetry.py  7 tests: fixtures valid, launch story, crash ends landed, bad rows rejected, interpolation, mock replay.
tests/test_krpc_adapter.py  11 tests with fake kRPC objects (speed frame, KSP stage number, solid+liquid fuel per stage, pod altitude and its fallback, stream cleanup, angular speed and its failure).
tests/test_events.py     53 tests: both fixtures fed at 10 Hz (each event once, in order, at the right times; crash ends in a crash), hand-built snapshots for every event type, None handling, rate limits, new-launch reset, config overrides, MissionMonitor log and radio-line updates.
tests/test_prices.py     7 tests: table rates, longest-match, unknown model is None, user rows, ledger cap and persistence.
tests/test_radio.py      14 tests: radio effect on a synthetic tone (length, not silent, no clipping, band-pass, static slider, Quindar beep), pitch shift length and pitch, babble text, chirps, speed-up.
tests/test_tts.py        31 tests: sentence split, countdown, exact silences, pronunciations, engine fallback, the speaker queue (babble cut by a callout, no overlap, mute, failures), real Kokoro (CPU provider check), Piper and Windows voice.
tests/test_callouts.py   34 tests with a fake OpenAI client: number validation, prompt/personas, settings and per-provider keys, spend cap, unpriced/no-key/offline fallbacks, error messages never contain the key, queue overflow, transcript.
voices/  data/           Gitignored. Kokoro models; logs and (later) mission files.
```

Not created yet (per the PLAN.md layout): `debrief.py`, `autopilot.py`.

`Telemetry` fields (all emitted identically by mock and kRPC): `t, vessel_name, situation, body, mean_altitude, surface_altitude, speed, horizontal_speed, vertical_speed, g_force, dynamic_pressure (Pa), atmosphere_density, apoapsis_altitude, periapsis_altitude (both above sea level), atmosphere_depth, throttle (0-1), current_stage, available_thrust, liquid_fuel_pct, stage_fuels ([[stage, pct], ...]), pitch, heading, roll, angular_speed (rad/s, Phase 2)`. `situation` is one of `pre_launch, flying, sub_orbital, orbiting, escaping, landed, splashed, docked`.

## Decisions and why

1. **Name: JebCom, package `jebcom`.** Noah asked for JebCom as the only change to the prompt. We also renamed the package and the kRPC client name (`krpc.connect(name="JebCom", ...)`) so nothing is half-renamed.
2. **uv + a managed Python 3.12, not a manual Python install.** Noah's system has only Python 3.14/3.15 and he will not install Python by hand (his DistillStudio project uses uv too). `setup.bat` installs uv with the official one-liner (`irm https://astral.sh/uv/install.ps1 | iex`) if missing, puts `%USERPROFILE%\.local\bin` on PATH for that window, runs `uv venv --python 3.12 .venv` (uv downloads its own 3.12; it is 3.12.9 here), then `uv pip install --python .venv\Scripts\python.exe -r requirements.txt`. The system Python is never touched. Everything runs via `.venv\Scripts\python.exe`. 3.12 is required because `librosa` 1.0.1 needs >=3.12 and `kokoro-onnx` needs <3.14.
3. **`websockets` is in `requirements.txt`.** Plain `uvicorn` has no WebSocket library, so `/ws` returned 404 and the page said "Lost contact". If a `.venv` predates this, re-run `setup.bat`.
4. **kRPC 0.8.0 API only.** Protocol v2, one TCP connection: `krpc.connect(name=, address=, port=50000)`. Never pass `rpc_port`/`stream_port` (0.7 API; port 50001 is WebSockets now). `krpc==0.8.0` is pinned. Streams: `conn.add_stream(getattr, obj, "attr")` with `.rate = 10`. Never invent a kRPC attribute; check https://krpc.github.io/krpc/0.8.0/python.html. Docs were fetched during Phase 1; their text is the source of truth over memory.
5. **kRPC adapter design.** A daemon thread reads streams at ~10 Hz into a `Telemetry`. Once a second it calls `conn.krpc.get_status()` (raises if the connection died, which triggers the reconnect loop, retry every ~3 s) and re-checks the active vessel and its body; streams are rebuilt when either changes. Fuel/altitude streams are rebuilt whenever `control.current_stage` changes (staging removes parts). Errors become plain-language messages in the UI; tracebacks go to `data/jebcom.log`.
6. **Mock and kRPC emit the identical `Telemetry` dataclass.** Fixtures are validated against its fields (unknown or missing fields rejected).
7. **Fixtures are generated** by `tools/make_fixtures.py` from keypoint curves, so numbers are self-consistent (vertical speed is the derivative of altitude, Q = 0.5 rho v^2). This already caught a real bug (apoapsis below altitude after liftoff). Mock timeline: pad until t=5 s, throttle up 5-6 s, `situation` leaves `pre_launch` at t=6; max-Q peak about t=45.5 s (24.5 kPa, ~5.2 km); staging 2→1 at t=70 and 1→0 at t=266; throttle to 0 at t=150 (first MECO); burn 268-325 s; periapsis passes 70 km at about t=318 (`orbiting`); crash fixture: engine cut at t=45, hard impact at t=112.5 (`landed`, g spike 21.5). The mock rocket starts at `current_stage = 2` and liftoff does not change the stage, so liftoff is not also a staging event.
8. **Mock mode is the default**, and the dashboard works with no API key and no KSP. Settings changes are saved to the gitignored `config.yaml`.
9. **Look and feel.** Gunmetal panels with CSS rivets, KSP-like orange and green, Exo 2 (UI) and Share Tech Mono (numbers) bundled offline with OFL texts. Navball, altimeter tape, staging stack are original canvas/DOM drawings. No official KSP art, logos, Kerbal likenesses, or sounds. (Phase 3 made Persona and the AI settings real; Mute and the voice/radio controls are still disabled placeholders.)
10. **Port 7865**, bound to 127.0.0.1 (DistillStudio uses 7861).
11. **Git:** repo initialized locally on `main`. Commits use the author "JebCom Dev <jebcom@localhost>" passed with `git -c`, because no git identity is configured and Noah's global config must not be changed. `config.yaml`, `voices/`, `data/`, `.venv/` are gitignored. Remote: `origin` = https://github.com/cherubuffs-ops/JebCom.git, branch `main` (pushed). Ask before pushing anywhere else.

### Live-test fixes (found on Noah's first real flight; all fixed in `jebcom/telemetry.py`, UI untouched)

12. **Speeds read 0 -> use the body reference frame.** `vessel.flight()` defaults to the vessel's own surface frame, which moves with the ship; the 0.8.0 docs say speeds there "will be zero". Speed, horizontal speed and vertical speed come from `vessel.flight(vessel.orbit.body.reference_frame)`. Altitude, g, Q and pitch/heading/roll still use the default flight object. Streams are rebuilt on a sphere-of-influence change.
13. **Fuel = liquid + solid.** `SolidFuel` is a separate resource from `LiquidFuel`, so reading only `LiquidFuel` showed 0% for booster stages and a flat 100% total while boosters burned. Fuel is now `LiquidFuel + SolidFuel` (Oxidizer skipped; it tracks liquid fuel). The `liquid_fuel_pct` field therefore means liquid + solid propellant remaining.
14. **Decouple-stage fuel bars.** Per-stage fuel iterates `vessel.decouple_stages` (each `Stage` has `.number` and `.resources(cumulative=False)`) instead of guessing stage indices with `decouple_stage_at`. Stages with no fuel capacity are not listed. In live play, stages that have been decoupled disappear from the list; the mock keeps them at 0%. Anything consuming `stage_fuels` must not assume a fixed set of stages.
15. **Stage off-by-one.** kRPC's `control.current_stage` read 6 on the pad while KSP's counter showed 5 (the docs claim they match; the live test did not). `Telemetry.current_stage = max(raw - 1, 0)` via `ksp_stage_number()`. The mock fixtures already use KSP-style numbers.
16. **Pod altitude instead of center of mass.** `Flight.mean_altitude` is measured at the center of mass; KSP's altimeter follows the root part (command pod / probe core), which sits ~11 m above the center of mass when upright (83 m vs 95 m on the pad; `krpc_probe.py` measured 11.4 m, then 3.3 m as the ship tilted). `Telemetry.mean_altitude` is now `|root.position(body.reference_frame)| - body.equatorial_radius`, falling back to the real `mean_altitude` if the root part is unreadable. The field name is unchanged on purpose. `surface_altitude` is still center-of-mass.
17. **`tools/krpc_probe.py`** exists so future mismatches are diagnosed from data, not guessed.

### Kokoro voice notes (planned in Phase 3, built in Phase 4: see "Phase 4 decisions" below)

Baseline (from PLAN.md): Kokoro ONNX on CPU, `kokoro-onnx==0.6.1` plus the CPU `onnxruntime` wheel. Never install `onnxruntime-gpu`, `kokoro-onnx[gpu]`, or torch. The official PyTorch `kokoro` package (v0.9.4) is deliberately not used: it pulls PyTorch and auto-selects CUDA unless `device='cpu'`, a VRAM trap next to KSP's ~13 GB. `setup.bat` already downloads `voices\kokoro-v1.0.onnx` and `voices\voices-v1.0.bin`. If eSpeak is not found on Windows: install the eSpeak NG MSI and set `PHONEMIZER_ESPEAK_LIBRARY` to `C:\Program Files\eSpeak NG\libespeak-ng.dll`, and tell Noah in plain language. Pitch shifting uses `librosa.effects.pitch_shift`; never `pedalboard` (GPLv3 / Rubber Band). Fallbacks: Piper (`from piper_tts import PiperVoice`, never `use_cuda=True`), then Windows SAPI (`pyttsx3`), then optional AllTalk. Radio and Kerbal effects apply to every engine.

Noah's Phase 4 decisions (these override the PLAN.md default voice):

1. **Default voice `bm_george`, speed `0.9`, `lang="en-gb"`** (bm_ voices are British; use `en-gb`, not `en-us`). Verified on this machine: `bm_george` is in `voices-v1.0.bin` (also `bm_daniel`, `bm_fable`, `bm_lewis`), and `kokoro.create(..., voice="bm_george", speed=0.9, lang="en-gb")` works and returns 24000 Hz audio. Keep voice, speed and language in `config.yaml` and selectable in Settings. At startup check `kokoro.get_voices()` contains the configured voice and give a plain error if not.
2. **onnxruntime limited to 4 CPU threads, CPU provider only**, so voice synthesis cannot starve KSP. Verified working on this machine with kokoro-onnx 0.6.1's `Kokoro.from_session`:

```python
import onnxruntime as ort
from kokoro_onnx import Kokoro
so = ort.SessionOptions(); so.intra_op_num_threads = 4; so.inter_op_num_threads = 1
session = ort.InferenceSession("voices/kokoro-v1.0.onnx", sess_options=so, providers=["CPUExecutionProvider"])
kokoro = Kokoro.from_session(session, "voices/voices-v1.0.bin")
```
   Make the thread count a config value (default 4). Log `session.get_providers()` at startup and require `['CPUExecutionProvider']`.
3. **Split every callout into sentences and synthesize each separately**, then join the audio with silence of a configurable length (config keys such as `tts.gap_period_ms: 350`, `tts.gap_bang_ms: 500`, `tts.gap_countdown_ms: 500`):
   - 350 ms of silence after a sentence ending in a period.
   - 500 ms after a sentence ending in `!`, and 500 ms before countdown numbers (for example "T minus 10 ... 9 ... 8" or "Three. Two. One.").
   - Insert silence as zeros at the sample rate (`np.zeros(int(sr * ms / 1000), dtype=np.float32)`), before radio effects and pitch shifting, so squelch, band-pass and the end beep wrap the whole call once. Do not add a pause after the final sentence (the Quindar beep follows directly).
   - Note: `Kokoro.create()` has its own `sentence_pause` / `clause_pause` arguments (defaults 0.25 s and 0.1 s). Leave them at defaults or set them to 0 and own the gaps in our code, but do not stack both. Use one place for gap logic and unit-test it (sentence splitting, correct number of silent samples, countdown detection).
4. **`pronunciations.yaml` respelling dictionary** in the repo root (committed, editable by Noah, loaded at TTS time). Maps KSP words to respellings Kokoro says correctly. Applied to the text sent to TTS only: never to the log, captions, or the LLM prompt. Match whole words, case-insensitive, longest match first (so "Max Q" and "delta-v" win over shorter fragments), apply before sentence splitting. Starting entries (these are first guesses; tune by ear and keep them in the YAML, not in code):

```yaml
Kerbin: "Kur-bin"
Mun: "Muhn"
Minmus: "Min-muss"
Duna: "Doo-nuh"
Eeloo: "Ee-loo"
apoapsis: "uh-POP-suh-sis"
periapsis: "pair-ee-AP-suh-sis"
delta-v: "delta vee"
Max Q: "Max Kyoo"
```
   Add a test that a dictionary entry is applied (and that unrelated words are untouched), and a "listen test" step in the Phase 4 checkpoint so Noah can say which words still sound wrong.
5. Real callouts always interrupt babble; callouts never overlap each other; Mute silences everything (see PLAN.md Phase 4).

## Known issues and TODOs

- **Rename the "LIQUID FUEL" label to "FUEL".** The number is liquid + solid propellant now. Change the label in `web/index.html` (and any text in `web/app.js`); consider renaming the field `liquid_fuel_pct` to `fuel_pct` in `telemetry.py`, `make_fixtures.py` (regenerate fixtures), `tests/`, and `web/app.js` in one small change. Do this when the UI is next touched, or when Noah asks.
- **Layout gaps.** The grid leaves empty space under the left-column Telemetry panel (the right column is taller), and the Mission Log, Telemetry Source and Voice & AI panels are placeholder-sized. The Mission Log now has real content (Phase 2); the layout was not changed. Minimum content width is ~640 px for the left column. Cosmetic only.
- Mock playback uses the wall clock and keeps running with no browser; Restart, scenario change, and mode change reset it. `Telemetry.t` is universal time for kRPC but seconds-from-start for mock.
- Live adapter: when the vessel disappears (destroyed, scene change) it sets the snapshot to `None` and shows "Connected, but no vessel found". The detector handles this (Decision 23). Quitting to the Space Center after a flight that had not ended counts as "vessel lost".
- **Not yet tested against a real KSP flight (Phase 2):** which decouple stage's fuel is "the stage that is burning" is unsettled, so low fuel may fire at an odd moment live (it falls back to the vessel total if no entry matches `current_stage`). Run `tools/krpc_probe.py` on a staged rocket. Also unverified live: the 12 m/s crash threshold, the 1 rad/s tumble threshold, and whether `situation` flickers around liftoff or landing. All are in `events:` config.
- Orbit on an airless body (Mun, Minmus) uses the 70 km fallback altitude, so a low Mun orbit is not announced. Only Kerbin is covered by the plan.
- Switching vessels mid-flight (without returning to the pad) does not reset the detector; revert to launch or restart to reset.
- No favicon (harmless 404). `web/screenshot.png` does not exist (README placeholder).
- `run.bat` opens the browser immediately; the page now retries until the server answers (fixed after Phase 2), and the server sends `Cache-Control: no-cache` so a cached old `app.js` cannot hide an update. After any Python change, close the run.bat window and start it again.
- Crash fixture peak Q (75 kPa) is unrealistic; harmless for tests.
- **Phase 3 not yet tried with a real provider.** The provider base URLs, the `max_tokens` / `max_completion_tokens` handling, and `GET /models` for Find models are written from memory of the providers' docs and were only tested against a fake server and fake clients. The December 2026 model names (`deepseek-flash`, `gemini-3.5-flash-lite`, `gpt-6-luna`) come from the plan and DistillStudio and could not be checked here. If a real call fails, read `data/jebcom.log` and the banner, then fix from the provider's official docs, not by guessing. No real local model (LM Studio / Ollama) was tried either.
- A radio line that arrives after Noah switches provider or model is billed to the model that was called, not the new one; harmless but possible.
- The cap uses a rough worst case (4 characters per token). Providers that count reasoning tokens inside `completion_tokens` are covered because real usage is billed afterwards.
- Reset-spend has no history; there is no per-flight or per-day breakdown.
- **Phase 4 not yet heard by a person.** Everything was tested with real Kokoro output measured (length, level, no silence, CPU provider) and with the sound device swapped for a recorder; a real winsound clip was only played as silence. Whether it sounds right (voice, speed 0.9, pronunciations like "Kur-bin", how loud the static is, whether babble is pleasant) needs Noah's ears. Tune `pronunciations.yaml`, speed and static from there. Loudness is not normalised across callouts.
- Long spoken lines delay later ones: at speed 0.9 a 15-word line takes about 6 to 10 s, and a callout waits its turn behind the one playing (max 3 waiting, oldest dropped). A callout is never dropped for being old, only for overflow. If this matters in a real flight, add an age limit in `Speaker.say` or shorten the prompt's word target.
- AllTalk is untested (see Decision 43). Piper and the Windows voice were exercised with real synthesis but never listened to.
- The Windows voice (SAPI) goes through pyttsx3, which makes a temporary WAV per sentence (slower, about 1 s each); fine as a fallback.
- Speaker volume is whatever Windows' default device is set to; there is no volume slider.
- Not built yet: debrief, autopilot.

## Phase 2 decisions (event detection)

18. **MECO and SECO.** The first engine cutoff is **MECO** (main engine cutoff), the second is **SECO** (second engine cutoff), as in real mission control. Later cutoffs are not announced. In the mock launch MECO is at t=150 and SECO at t=325. A cutoff means: throttle under 2% or `available_thrust` = 0, for 0.5 s, after a burn of at least 3 s, while flying. A thrust gap within 3 s after staging is treated as the gap between stages, not a cutoff. The crash fixture also logs a MECO (the engine cut at t=45); that is accepted.
19. **Extra events Noah asked for:** `leaving_atmosphere` (crossing `atmosphere_depth` upward) and `reentry` (dropping back below it), with 250 m of hysteresis so jitter at the edge cannot flip-flop. They fire on any crossing, not once per flight. No events on airless bodies (`atmosphere_depth` 0). "Go for launch" was skipped on purpose.
20. **Tumble is documented, so it is built.** `Vessel.angular_velocity(reference_frame)` is in the 0.8.0 docs (vector, magnitude = rad/s). It is streamed in the body frame and stored as the new `Telemetry.angular_speed` (rad/s). Tumble = at least 1.0 rad/s (about 57 deg/s) for 0.5 s; it cannot fire again until the rate drops under half the threshold, plus the 10 s rate limit. The crash fixture now rolls at 90 deg/s (1.57 rad/s) after the engine cut, and both fixtures were regenerated with `angular_speed`.
21. **Event types:** `liftoff, max_q, staging, meco, seco, low_fuel, orbit_achieved, leaving_atmosphere, reentry, tumble, crash, flight_over`. `flight_over` is a soft touchdown/splashdown, or the vessel disappearing while orbiting (so a gentle landing still ends the flight in the log). `crash` is a touchdown at 12 m/s or more (or 10 g or more) in the last five snapshots, or the vessel disappearing while flying or sub-orbital. After either, the detector stays quiet until a new launch.
22. **Liftoff, joining mid-flight, and the pad.** Liftoff fires when `situation` leaves `pre_launch`, or when the vessel rises (more than 1 m/s) under throttle. If the first snapshot is already flying, liftoff is not announced, and an orbit that already exists is not celebrated. Pressing space on the pad (stage number drops while `pre_launch`) is not "staging".
23. **None handling.** The kRPC adapter briefly reports None on transient read errors, so the detector only calls the vessel lost after 20 None feeds in a row (about 2 s). `MissionMonitor` accepts None too.
24. **Low fuel** uses the `stage_fuels` entry whose stage equals `current_stage`; otherwise the vessel total (only if the craft has any fuel capacity). It fires once per stage per flight (plus the 20 s rate limit), so a long burn does not nag.
25. **New launch** (detector resets itself and the log clears): the situation returns to `pre_launch` after a flight, or telemetry time goes backwards (revert, mock restart). The log is also cleared on mock Restart, scenario change, mode change and Reconnect. The log lives in memory only until Phase 3 writes JSONL; a new launch erases the previous flight's log, which Phase 5 (debrief) must keep in mind.
26. **Server loop and websocket.** One `asyncio` task in `app.py` feeds a single `MissionMonitor` at 10 Hz whether or not a browser is open. `/ws` sends `{status, telemetry, events, log_epoch}`: each event has a global increasing `id`; a new `log_epoch` tells the browser to clear its log; the browser ignores ids it has already shown, so reconnects never duplicate rows. The log row shows time since liftoff (`T+mm:ss`, or `T-  --:--` before liftoff).
27. **Thresholds** live in `EventConfig` (defaults in code) and are overridable under `events:` in `config.yaml`; `config.example.yaml` lists them all. Unknown keys are logged and ignored.

## Phase 3 decisions (LLM callouts)

28. **Flow.** Event detector logs the factual caption instantly. `CalloutRunner.submit` (called from the 10 Hz `event_loop` in `app.py`, never blocks) marks the entry `pending` and queues it. One background worker calls `CalloutService.call` in a thread and attaches the result to the entry (`entry["callout"]`). At most 4 calls wait; older ones are dropped with status `skipped` (their caption is already logged). A flight that was cleared (new launch) while a call was waiting is ignored.
29. **Callout statuses** (`entry["callout"]["status"]`): `pending`, `ok` (has `text`, `model`, `cost_usd`), `discarded` (the reply contained a number that was not in the data; billed, not shown), `error` (timeout, bad key, etc.; plain message in `note`), `skipped` (queue overflow), and four "reasons not to call at all" that the UI hides because a banner covers them: `no_key`, `offline` (local server not answering), `cap`, `unpriced`. In every non-`ok` case the factual caption is what stays in the log. Phase 4 should speak `callout.text` if `status == "ok"`, else the caption.
30. **Number validation** (`callouts.validate_line`): every digit number and every spelled-out number in the reply must match a number in the payload or the caption. Rounding is allowed to the precision written ("25" is fine for 24.5; "24.9" is not). km <-> m (and m/s <-> km/s) rewrites are allowed only for payload keys ending `_km`, `_m`, `_ms`. A lone "one" is ignored (ordinary word); 0 is always allowed. Spoken decimals ("twenty four point five") are rejected on purpose; the prompt asks for digits. Also rejected: empty reply, more than 45 words. Markdown, emoji and quotes are stripped first.
31. **Prices** (`prices.py`): `DEFAULT_PRICE_TABLE`, `PRICE_SOURCES`, `DISCLAIMER` copied from DistillStudio's `pricing.py` (checked December 5, 2026; the zip is in Noah's Downloads). `rates_for` is DistillStudio's exact-then-longest-key match. Unknown cloud models return None and are never called (state `unpriced`) until Noah adds a price row (stored under `llm.price_table` in `config.yaml`, user rows win over defaults). DistillStudio's legacy-price merging was not copied (JebCom has no old rows to migrate). Local providers (LM Studio, Ollama, or a `custom` base URL pointing at localhost) are free, decided by provider not model name.
32. **Spend cap** (`prices.SpendLedger`): before each cloud call the worst case (prompt chars / 4 tokens in, 120 tokens out) must fit under the cap; otherwise state `cap`, no call. After each call the real `usage` tokens are priced and added; if the provider sends no usage the call is billed at the worst case. Total is saved in `data/spend.json` so restarting does not reset it; the dashboard has a "Reset spend" button (with a confirm). The cap and the price table are only as accurate as the numbers entered (disclaimer is in the Prices panel).
33. **Keys.** Stored per provider in `config.yaml` under `llm.api_keys` (gitignored). A key is only ever sent to its own provider's base URL; `llm.base_url` is only used by the `custom` provider, so switching provider can never send a key somewhere else. The API never returns a key (only `has_key`). Provider error text can echo part of a key, so UI messages use fixed friendly sentences and the log redacts the key. Older single `llm.api_key` configs are migrated.
34. **Call details.** Official `openai` library, `max_retries=0`, timeout `llm.timeout_s` (default 6 s), `max_tokens` 120 (OpenAI provider uses `max_completion_tokens`; on a 400 about the parameter name it retries once with the other name, which costs nothing because it was rejected). `temperature` is not sent (some models reject it). Prompt: `callouts.SYSTEM_PROMPT` + persona text; user message = event type, caption, numbers JSON. Personas: `calm_flight_director` (default) and `panicking_intern`, picked in the dashboard (`config["persona"]`).
35. **Providers** (`callouts.PROVIDERS`): deepseek (default, `deepseek-flash`), gemini, openai, xai, anthropic, lmstudio, ollama, custom. Base URLs are the providers' OpenAI-compatible endpoints from memory of their docs: DeepSeek `https://api.deepseek.com`, Gemini `https://generativelanguage.googleapis.com/v1beta/openai/`, OpenAI `https://api.openai.com/v1`, xAI `https://api.x.ai/v1`, Anthropic `https://api.anthropic.com/v1/`, LM Studio `http://127.0.0.1:1234/v1`, Ollama `http://127.0.0.1:11434/v1`. **Not yet verified with a real key** (see Known issues). "Find models" calls `GET /models`.
36. **Status and banners.** `service.status()` rides along on every websocket message as `llm`. UI banners (top of page): "Voice of mission control is offline - events are still being logged" (no key, or local server not answering; local server is probed every 4 s), spend cap reached, unpriced model, last error. A persistent VRAM warning shows when a local provider is selected and kRPC is connected (the plan's "or a KSP process is visible" check was not built; connected kRPC only).
37. **Mission transcript.** Every event and every radio line is appended as JSON lines to `data/missions/<timestamp>_flight.jsonl`, one file per flight (a new launch starts a new file). The in-memory log is `MissionMonitor.entries`. Log entries now carry `rev` and `callout`; `/ws` sends entries that are new or changed since the client's last `rev`, and the browser updates rows by id.

38. **Wait time and Grok thinking (added after Noah's first real run).** His live test with xAI `grok-4.3` timed out at 6 s on every call (nothing recorded as spent; xAI may still have billed those requests). `api.x.ai` itself answered in about 0.1 s, so it was the model's thinking time, not the network or key. Added: a "Wait up to (seconds)" box (`llm.timeout_s`, clamped 2 to 60, default 6) and an xAI-only "Thinking" selector (`llm.reasoning_effort`: model default / none / low / medium). Per xAI's docs (docs.grok.com reasoning page, "Last updated November 30, 2026"): `reasoning_effort` is accepted by grok-4.3, 4.5, 4.6, 4.7; grok-4.3 defaults to `low` and is the only one that accepts `none` (others return 400); newer models cannot turn thinking off. It is sent through `extra_body` and only when provider is `xai` and a value is chosen. Also: the same docs say thinking tokens may be reported outside `completion_tokens`, so billing now uses `max(completion_tokens, total_tokens - prompt_tokens)`, which can only make the cap more cautious. The timeout message now points to the wait box.

## Phase 4 decisions (voice, radio effect, Kerbal mode)

39. **What is spoken, and when.** `CalloutRunner._finish` calls `on_final(text)` (wired to `speaker.say`) the moment a callout is final: the AI line if `status == "ok"`, otherwise the factual caption (`discarded`, `error`, `no_key`, `offline`, `cap`, `unpriced`). `skipped` and `pending` are not spoken (`callouts.spoken_text`). Speech never waits on the LLM: with no key, captions are spoken.
40. **Kokoro, CPU only (Noah's decisions).** `tts.KokoroEngine` builds `onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])` with `intra_op_num_threads = tts.threads` (default 4) and `inter_op_num_threads = 1`, then `Kokoro.from_session`. It logs `session.get_providers()` at startup ("Kokoro onnxruntime providers: ['CPUExecutionProvider'] ...") and **refuses to start unless that list is exactly `['CPUExecutionProvider']`**. Default voice `bm_george`, speed 0.9, `lang` derived from the voice (`b*` -> `en-gb`, else `en-us`) unless `tts.lang` is set. It checks the voice exists in `get_voices()` and speaks a test line at load (which also proves eSpeak works; on failure the plain message tells him to install the eSpeak NG MSI and set `PHONEMIZER_ESPEAK_LIBRARY`). Measured here: load about 1 s, about 6 to 7x faster than real time, about 1 s to render a callout. No torch, no GPU wheels, no `pedalboard`.
41. **Sentence gaps are ours.** Each sentence is spoken separately and joined with exact silence (zeros at the sample rate): 350 ms after `.` or `?`, 500 ms after `!`, 500 ms before a countdown number (`10`, `Three.`, `T minus 10`), none after the last sentence (the Quindar beep follows directly). Kokoro's own `sentence_pause` is set to 0 so gaps are not stacked; its default 0.1 s clause pause inside a sentence is kept. Keys `tts.gap_period_ms`, `gap_bang_ms`, `gap_countdown_ms`. Code: `split_sentences`, `is_countdown`, `gap_ms_after`, `join_with_gaps` (all unit-tested).
42. **`pronunciations.yaml`** (repo root, committed, editable while running, re-read when its modified time changes). Applied to the spoken text only, never the log, captions or LLM prompt. Whole words, any case, longest match first, one pass (a respelling is never respelled again), apostrophes count as word characters so `m` -> `meters` cannot turn "I'm" into "I'meters". It ships with Noah's starting entries plus caption units (kPa, km, m/s, deg/s, %, MECO, SECO, Max-Q, x). All respellings are first guesses; **Noah tunes them by ear**.
43. **Engines and fallback** (`tts.SynthManager`): Kokoro -> Piper -> Windows voice (pyttsx3 / SAPI), plus optional AllTalk. The chosen engine loads on first use; if it cannot start it falls back down the chain and remembers a plain-language reason that the dashboard shows ("Kokoro (CPU) could not start: ... Run setup.bat again ... Using Windows voice (SAPI) instead."). Failures are remembered so a broken engine is not retried for every callout; changing the engine in the dashboard resets that and loads the new engine in the background. Piper voice `en_US-lessac-medium` (`.onnx` + `.onnx.json`) lives in `voices/` and is downloaded by `setup.bat` (non-fatal); `PiperVoice.load(..., use_cuda=False)`. **AllTalk is implemented from the plan's description and NOT tested against a real AllTalk** (it only checks that something answers on port 7851, then POSTs `/v1/audio/speech`).
44. **Radio effect** (`radio.py`, numpy + scipy only, on by default, toggle plus static slider 0 to 100). Order: 40 ms decaying-noise squelch click -> 25 ms gap -> speech through a 3rd-order Butterworth band-pass 300 to 3000 Hz (`butter(..., output="sos")` + `sosfilt`), renormalised, plus band-limited hiss and a few crackle pops under it (hiss RMS 0.06 at slider 100) -> 60 ms -> 160 ms 2525 Hz Quindar-style beep. Output is capped at 0.95 so it never clips. Applies to every engine because it runs on the final audio.
45. **Kerbal mode** (off by default). `librosa.effects.pitch_shift` (+4 semitones default, slider 0 to 8), length preserved (tested within 4 samples). Babble (`radio.babble_clip`): the current engine speaks made-up syllable strings (36 syllables chosen not to be English words; no digits), sped up by resampling 1.45 to 1.7x (higher and faster on purpose), through the radio effect without the end beep, plus synthesized chirps (sweeps, double beeps, noise hits). Frequency setting off / rare (25 to 50 s) / occasional (10 to 20 s) / chatty (4 to 9 s), jittered. Kerbal mode changes nothing in the detector, prompt or log.
46. **Playback and the queue** (`tts.Speaker`, one worker thread). Callouts are spoken one at a time in order; at most 3 wait (older ones are dropped). A callout that arrives while babble plays cuts it immediately (`output.stop()`). Babble only starts when nothing is playing or queued. Mute empties the queue, cuts whatever is playing (callout or babble), and keeps babble silent; the muted state is saved in `config.yaml` (`tts.muted`). Playback is `winsound.PlaySound` on a small temporary WAV in `data/audio/` (winsound cannot play from memory asynchronously); `SND_PURGE` stops it. No new dependency (`sounddevice` was not installed).
47. **API and UI.** `GET/POST /api/voice` (engine, voice, speed, radio_effect, static_amount, kerbal_mode, pitch_semitones, babble, muted; every value is range-checked), `POST /api/voice/test` ("Test voice" button speaks a short radio check). `/ws` carries `voice` status (muted, speaking, active engine, CPU-only flag, plain message). The page reloads its settings when the websocket reconnects, so restarting `run.bat` with the tab open no longer leaves stale values.
48. **Config.** Configs that never had the Phase 4 keys (`tts.speed` missing) are moved once to `bm_george` (the Phase 0 example's `af_sarah` was never used). YAML reads an unquoted `off` as the boolean False, so `tts.babble` is normalised to the text `"off"` on load and quoted in `config.example.yaml`.

## Phase 5: what to do next

Do not start until Noah confirms Phase 4. Re-read Phase 5 in `PLAN.md`. The mission transcript already exists (`data/missions/<timestamp>_flight.jsonl`, one JSON object per event and per radio line; a new launch starts a new file and clears the in-memory log, so the debrief must read the file or take a copy before a new launch). Needed: end-of-flight detection (crash / `flight_over` events already exist; also a manual "End mission / debrief" button and disconnect after a completed orbit), a debrief written to the UI and to `data/missions/<timestamp>_debrief.md` (title, event timeline, peak altitude, peak Q, peak G, orbit achieved or not, and a short LLM summary under the same no-invented-numbers rule, falling back to the timeline alone), and a clickable list of past missions. Peak altitude, Q and G are not tracked yet (the detector does not record them); add that to the monitor, not to the LLM.
