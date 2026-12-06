# HANDOFF

Developer notes for whoever (human or AI chat) works on JebCom next. Read `PLAN.md` first: it is the full original spec. This file says what is built, what we decided, and what to do next. Update it at the end of every phase.

Owner: Noah (not a coder; pastes work into Cursor, cannot debug vague errors). Work in small phases, STOP after each one, tell him how to test it in plain language, and wait for him to say it worked.

## Status

| Phase | State |
|---|---|
| 0. Skeleton + `tools/krpc_ping.py` | Built. `setup.bat` confirmed working by Noah. Ping script against real KSP: not explicitly confirmed. |
| 1. Telemetry dashboard + mock mode | Built. Mock mode tested by agent; Noah confirmed the GUI and a live kRPC connection. Live-test bugs (speeds, fuel, stage number, altitude) fixed, see decisions 13-17; Noah has not yet re-confirmed the fixes. |
| 2. Event detection | **Next.** See "Phase 2 plan" below. |
| 3 to 6 | Not started. |

Do not start Phase 2 until Noah confirms Phase 1 (or tells you to go ahead).

## Decisions and why

1. **Name: JebCom, package `jebcom`.** The prompt says "Kerbal CapCom" / package `capcom`. Noah asked for JebCom as the *only* change. We also renamed the package (`capcom` to `jebcom`) and the kRPC connection name (`krpc.connect(name="JebCom", ...)`) so nothing is half-renamed. `PLAN.md` still says Kerbal CapCom in its body; read it as JebCom.
2. **uv + managed Python 3.12 instead of a manual Python install.** Noah's machine has system Python 3.14 and 3.15 only, and he does not want to install Python by hand (his DistillStudio project uses uv too). `setup.bat` installs uv with the official one-liner (`irm https://astral.sh/uv/install.ps1 | iex`) if missing, adds `%USERPROFILE%\.local\bin` to PATH for that window, runs `uv venv --python 3.12 .venv` (uv downloads its own Python 3.12; the venv ended up on 3.12.9), then `uv pip install --python .venv\Scripts\python.exe -r requirements.txt`. The system Python is never touched. `run.bat` and the ping test use `.venv\Scripts\python.exe` directly. Python 3.12 is required because `librosa` 1.0.1 needs >=3.12 and `kokoro-onnx` needs <3.14.
3. **`websockets` added to `requirements.txt`.** Plain `uvicorn` has no WebSocket library, so `/ws` returned 404 and the dashboard said "Lost contact". Found during the first browser test. Anyone whose `.venv` was built before this fix must re-run `setup.bat` (or `uv pip install --python .venv\Scripts\python.exe websockets`).
4. **kRPC 0.8.0 API only.** Protocol v2, one TCP connection, `krpc.connect(name=, address=, port=50000)`. Do NOT add `rpc_port`/`stream_port` (0.7 API; 50001 is WebSockets now). Pinned `krpc==0.8.0`. Per-stage fuel uses `vessel.decouple_stage_at(stage=n).resources(cumulative=False)` with `.amount("LiquidFuel")` / `.max(...)`, copied from the 0.8.0 launch-into-orbit tutorial (the older `resources_in_decouple_stage` name was deliberately not used). Streams are `conn.add_stream(getattr, obj, "attr")` with `.rate = 10`.
5. **kRPC adapter design.** A daemon thread (`KrpcAdapter`) reads streams at ~10 Hz into a `Telemetry` snapshot. Once a second it calls `conn.krpc.get_status()` (raises if the connection died, which sends us to the reconnect loop) and re-checks `active_vessel`; streams are rebuilt when the vessel changes. Errors never reach the UI as tracebacks; the UI gets a plain checklist message. Reconnect retries every ~3 s.
6. **Mock and kRPC emit the identical `Telemetry` dataclass** (`jebcom/telemetry.py`). Fixtures are validated against the dataclass fields (unknown or missing fields are rejected).
7. **Fixtures are generated, not hand-typed.** `tools/make_fixtures.py` builds `fixtures/mock_launch.json` and `fixtures/mock_crash.json` from keypoint curves (PCHIP) so values stay self-consistent (vertical speed = derivative of altitude, Q = 0.5 rho v^2). Re-run it after editing; it validates every row. This caught a real bug (apoapsis dipped below altitude just after liftoff).
8. **Mock mode is the default** (`mock_mode: true` in `config.example.yaml`). Settings changes from the dashboard are saved back to the gitignored `config.yaml`.
9. **Pad stage number.** The mock rocket starts at `current_stage = 2` on the pad and liftoff does NOT change the stage (so liftoff is not also a staging event). Staging happens at t=70 s (2 to 1) and t=266 s (1 to 0).
10. **Look and feel.** Gunmetal panels with CSS rivets, orange and green accents, Exo 2 (UI) and Share Tech Mono (numbers), bundled in `web/fonts/` with their OFL texts. Navball, altimeter tape and staging stack are original canvas/DOM drawings. No official KSP art, logos, Kerbal likenesses or sounds. Persona, Mute, and LLM/voice controls are shown disabled as placeholders for later phases.
11. **Port 7865** (not DistillStudio's 7861), bound to 127.0.0.1.
12. **Git:** the folder was not a git repo; it was initialized when this handoff was written. `config.yaml`, `voices/`, `data/`, `.venv/` are gitignored. Never commit API keys, voice models, mission logs, or telemetry.

### Live-test fixes (Phase 1 follow-up, verified against real KSP 1.12.5 + kRPC 0.8.0)

Noah's first live flight exposed five problems. All fixed in `jebcom/telemetry.py` (UI untouched) and covered by `tests/test_krpc_adapter.py`, which uses fake kRPC objects that mimic the documented behavior.

13. **Speeds read 0.** `vessel.flight()` defaults to the vessel's own surface frame, which moves with the ship (the 0.8.0 docs say speeds there "will be zero"). Speed, horizontal speed and vertical speed now come from `vessel.flight(body.reference_frame)`. Altitude, g, Q, pitch/heading/roll still use the default flight object. Streams are rebuilt if the body (sphere of influence) changes.
14. **Fuel read only `LiquidFuel`.** `SolidFuel` is a separate resource, so a solid-booster stage showed 0% and the liquid upper stage showed 100%, and the vessel total sat at 100% while boosters burned. Fuel is now `LiquidFuel + SolidFuel` (Oxidizer is skipped; it tracks liquid fuel). Per-stage fuel iterates `vessel.decouple_stages` (each `Stage` has `.number` and `.resources(cumulative=False)`) instead of guessing stage indices with `decouple_stage_at`; stages with no fuel capacity are not listed. Fuel streams are rebuilt whenever `control.current_stage` changes, because staging removes parts. NOTE: the `liquid_fuel_pct` field (and the "LIQUID FUEL" label in the UI) now means liquid + solid propellant remaining. Rename the field/label when the UI is next touched.
15. **Stage number off by one.** kRPC's `control.current_stage` read 6 on the pad while KSP's counter showed 5 (the docs claim they match; the live test did not). `Telemetry.current_stage` is now `max(raw - 1, 0)`, via `ksp_stage_number()`. The mock fixtures already use KSP-style numbers, so they are unchanged. Per-stage fuel entries use the decouple stage's own number; the UI highlights the entry equal to `current_stage`.
16. **Altitude 83 m vs KSP's 95 m on the pad.** `Flight.mean_altitude` is measured at the vessel's center of mass; KSP's altimeter follows the root part (command pod / probe core), which sits ~11 m above the center of mass when upright. Verified with `tools/krpc_probe.py`: root-part altitude minus center-of-mass altitude was 11.4 m, then 3.3 m as the ship tilted. `Telemetry.mean_altitude` is therefore now the root part's altitude: `|root.position(body.reference_frame)| - body.equatorial_radius`. If the root part cannot be read it falls back to the real `mean_altitude`. The field name is unchanged on purpose. Not yet compared against KSP's number by eye after the fix; ask Noah to confirm.
17. **Diagnostic tool:** `tools/krpc_probe.py` prints raw vs displayed stage, speed in both frames, the three altitude candidates, and every decouple stage's fuel. Run it whenever a live number disagrees with KSP.

### Kokoro / voice notes (Phase 4; only the downloads exist today)

- Default TTS is **Kokoro ONNX on CPU** via `kokoro-onnx==0.6.1` plus the CPU `onnxruntime` wheel. KSP with 4K textures already uses ~13 of 16 GB VRAM, so nothing audio-related may touch the GPU. Never install `onnxruntime-gpu`, `kokoro-onnx[gpu]`, or torch.
- The official PyTorch `kokoro` package (v0.9.4) was deliberately NOT used: it pulls PyTorch and auto-selects CUDA unless `KPipeline(..., device='cpu')` is passed. That is a VRAM trap on this machine.
- `setup.bat` already downloads `voices\kokoro-v1.0.onnx` and `voices\voices-v1.0.bin` from the `model-files-v1.1` release. If a download fails it warns and continues (SAPI fallback later).
- API: `Kokoro(model_path, voices_path).create(text, voice="af_sarah", speed=1.0, lang="en-us")` returns `(samples, sample_rate)`.
- If eSpeak is not found on Windows: install the eSpeak NG MSI and set `PHONEMIZER_ESPEAK_LIBRARY` to `C:\Program Files\eSpeak NG\libespeak-ng.dll`. Tell Noah in plain language.
- Pitch shifting uses `librosa.effects.pitch_shift` (ISC license). Do NOT use `pedalboard`: it is GPLv3 (Rubber Band is GPL-2-or-later) and would force the whole app under GPL.
- Fallback order: Piper (`from piper_tts import PiperVoice`; never `use_cuda=True`), then Windows SAPI via `pyttsx3`, then optional AllTalk. Radio and Kerbal effects must apply to all engines.
- Confirm in a startup log line that onnxruntime reports `CPUExecutionProvider`.

## File map

```
PLAN.md                  Full original spec (read first). Read "Kerbal CapCom" as JebCom.
HANDOFF.md               This file.
README.md                User-facing readme (stub, grows each phase).
setup.bat                uv install, venv (managed Python 3.12), pip install, Kokoro downloads, config copy.
run.bat                  Starts uvicorn on 127.0.0.1:7865 and opens the browser.
requirements.txt         krpc==0.8.0, kokoro-onnx==0.6.1, onnxruntime (CPU), websockets, etc.
config.example.yaml      Committed defaults. config.yaml is the real, gitignored copy.
pytest.ini               pythonpath=. so tests import jebcom.
.cursor/rules/jebcom.mdc Tells every chat to read PLAN.md + HANDOFF.md and update HANDOFF.md per phase.
jebcom/__init__.py       __version__ = "0.1.0"
jebcom/telemetry.py      Telemetry dataclass, MockAdapter, KrpcAdapter, TelemetrySource (mode/status manager).
jebcom/app.py            FastAPI: /api/settings, /api/reconnect, /api/mock/restart, /ws (10 Hz), static files. Logs to data/jebcom.log.
web/index.html           Dashboard layout.
web/style.css            KSP-inspired styling, @font-face for bundled fonts.
web/app.js               WebSocket client, navball + altimeter tape canvas, readouts, settings controls.
web/fonts/               Exo2-Variable.ttf, ShareTechMono-Regular.ttf, OFL-Exo2.txt, OFL-ShareTechMono.txt
fixtures/mock_launch.json  801 rows, 0.5 s step, 400 s orbital launch.
fixtures/mock_crash.json   227 rows, 113 s ascent, engine cut, tumble, hard impact.
tools/krpc_ping.py       Phase 0 connection test (prints version + vessel + altitude for 10 s).
tools/make_fixtures.py   Regenerates and validates both fixtures.
tools/krpc_probe.py      Read-only diagnostic: compares kRPC values with what KSP shows (stage, speed frames, altitude, per-stage fuel).
tests/test_telemetry.py  7 tests: fixtures valid, launch story, crash ends landed, bad rows rejected, interpolation, mock replay.
tests/test_krpc_adapter.py  9 tests with fake kRPC objects: speed frame, KSP stage number, solid+liquid fuel per stage, root-part altitude and its fallback, stream cleanup.
voices/ data/            Gitignored. Kokoro models; logs and (later) mission files.
```

Not created yet (per PLAN.md layout): `events.py`, `callouts.py`, `prices.py`, `tts.py`, `radio.py`, `debrief.py`, `autopilot.py`.

## How to run and test

- Setup (once): double-click `setup.bat`.
- Run: double-click `run.bat`, browser opens at http://127.0.0.1:7865. Mock mode is default.
- Tests: `.\.venv\Scripts\python.exe -m pytest -q` (16 pass).
- kRPC ping: `.\.venv\Scripts\python.exe tools\krpc_ping.py` with KSP on the pad and the kRPC TCP/IP server green on port 50000.
- Regenerate fixtures: `.\.venv\Scripts\python.exe tools\make_fixtures.py`.
- Manual dev server: `.\.venv\Scripts\python.exe -m uvicorn jebcom.app:app --host 127.0.0.1 --port 7865`. If you start one for testing, stop it afterwards (it holds port 7865).
- Handy: `uv` lives at `%USERPROFILE%\.local\bin`; in PowerShell run `$env:PATH="$env:USERPROFILE\.local\bin;$env:PATH"` before using it.

## Known issues and gaps

- **Live kRPC mode is untested** against real KSP. It follows the 0.8.0 docs, but field behavior (for example per-stage fuel for stages with no parts, `pitch/heading/roll` in the default reference frame) needs a real flight to confirm. `Telemetry.t` is universal time for kRPC but seconds-from-start for mock.
- Mock mode shows disconnected-style `connected: false`; only the `mode` field distinguishes it. Fine for now.
- The telemetry snapshot is only read inside the `/ws` handler (once per connected browser). **There is no server-side loop yet.** Phase 2 must add one (see below), or events will be missed or duplicated when zero or several browsers are open.
- Mock playback clock is wall-clock based and keeps running with no browser; "Restart" resets it. Switching scenario or mode restarts it.
- No favicon (harmless 404). `web/screenshot.png` does not exist yet (README references it as a placeholder).
- Fixed: `run.bat` originally contained a leftover "dashboard not built yet" message whose `)` broke the batch syntax inside an `if (...)` block, so double-clicking it did nothing. Lesson: never put `(` or `)` in `echo` text inside a batch `if` block. Always test `.bat` files with `cmd /c run.bat`, not just the Python behind them.
- `run.bat` opens the browser immediately; if the server is slow to start the page may need a refresh.
- `requirements.txt` only pins `krpc` and `kokoro-onnx`; others float. Pin them (`uv pip freeze`) when things are stable.
- Peak Q in the crash fixture is 75 kPa (fast fall); fine for tests but not realistic.
- Tumble detection needs an angular-velocity field that has NOT been looked up yet in the 0.8.0 docs. Look it up in the SpaceCenter docs (https://krpc.github.io/krpc/0.8.0/python/api/space-center/vessel.html); if not documented, skip it and note it here. Never invent an attribute.
- Not done / out of scope so far: LLM, TTS, radio, Kerbal mode, debrief, autopilot, mission log content, price table.

## Phase 2 plan (do this next, after Noah confirms Phase 1)

Goal: `events.py` detects flight events with no LLM, and the dashboard's Mission Log shows each one as a factual caption. Read the "Events the rules layer should detect (Phase 2)" and "Architecture" sections of `PLAN.md` first.

1. **`jebcom/events.py`**: pure Python, no kRPC import, unit-testable. A stateful `EventDetector` with `update(prev: Telemetry, cur: Telemetry) -> list[Event]` (or `feed(cur)`), plus `reset()`. `Event` dataclass: `type`, `ts` (telemetry `t`), `caption` (factual, e.g. "Max-Q: 12.3 kPa at 8.4 km"), `numbers` (dict of rounded real numbers for the LLM later).
2. **Events**: liftoff, max-Q (peak then ~10% fall, once per ascent, in atmosphere only), staging (`current_stage` decreases), MECO (thrust or throttle to ~0 after a powered ascent, not landed), low fuel (current-stage liquid fuel below 10%, rate limited; use the `stage_fuels` entry whose stage equals `current_stage`), orbit achieved (`periapsis_altitude` above `atmosphere_depth` and held briefly; never celebrate apoapsis alone), crash / flight over (situation `landed`/`splashed` after a hard impact, or vessel disappears mid-flight). Tumble only if a documented angular-rate field is found (see Known issues). Optional extras only if documented.
3. **Config**: thresholds and rate limits in `config.example.yaml` (low-fuel 20 s, tumble 10 s, generic 3 s; liftoff/max-Q/MECO/orbit once per flight, reset on a new launch). Load via the existing config in `app.py`.
4. **Wiring**: add a server-side collector task in `app.py` (asyncio background task started in `lifespan`, ~10 Hz) that reads `source.snapshot()`, runs the detector, appends events to an in-memory mission log, and broadcasts. The `/ws` handler should then send `{status, telemetry, events}` (new events, or the log since a given index) instead of polling the source itself. Reset the detector and clear the log on mock Restart, scenario/mode change, and a new launch.
5. **UI**: fill the Mission Log panel in `web/app.js`: timestamp (mission time), event type, factual caption. Newest at the bottom, auto-scroll. No flood of duplicates.
6. **Tests** (`tests/test_events.py`): run the detector over `mock_launch.json` and assert the expected events fire exactly once and in order, plus small hand-built snapshot pairs for each event type, plus the crash fixture. Expected mock timings: liftoff t about 6 s; max-Q peak about t=45.5 s (24.5 kPa at about 5.2 km), event fires once Q has fallen 10% from the peak; staging at t=70 and t=266; MECO at t=150 (throttle to 0); second engine cutoff at t=325; orbit achieved when periapsis passes 70 km at about t=318 (hold it briefly before firing); crash fixture: hard impact at t=112.5. Decide whether the second cutoff counts as MECO or a separate event and write it down here.
7. **Docs**: update this file's Status and file map, and the README, at the end of the phase.
8. **STOP** and give Noah plain-language test steps: run `.\.venv\Scripts\python.exe -m pytest -q`; run mock launch in the UI and check the log shows liftoff, max-Q, staging, MECO, orbit at sensible moments with no duplicates; try the crash scenario; optionally a real launch. Then wait for him to confirm before Phase 3.
