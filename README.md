# JebCom

![JebCom in action: a rocket climbing in KSP while mission control talks through the flight](docs/demo.gif)

An AI flight director for Kerbal Space Program 1. JebCom listens to your flight through the kRPC mod and talks to you like mission control: short radio calls for liftoff, max-Q, staging, engine cutoff, orbit, reentry and trouble, a few casual remarks in the quiet moments, and a spoken debrief when the flight ends.

- **Read-only.** JebCom only reads from the game. It never touches the controls, staging, throttle or targets.
- **Runs without an AI key.** The dashboard, the event log and a plain spoken voice work with no account. A cheap cloud model (or a small local one) makes the radio lines sound like a real controller.
- **Light on your PC.** The voice runs on the CPU, so it does not take video memory away from KSP.
- **Try it without KSP.** Mock mode replays a scripted launch or a crash.

Version 0.1.0. It was built for KSP 1.12.5 on Windows and has been flown live, but expect rough edges; see [Known limits](#known-limits).

## What you get

- **Dashboard** (in your browser): a navball-style attitude gauge, an altitude tape, a staging stack, live readouts, and the Mission Log. All drawn from scratch.
- **Event detection** in plain code, no AI: liftoff, max-Q, staging, MECO and SECO, low fuel, leaving the atmosphere, reentry, orbit achieved, tumble, hard g-loads, low power, targets, new worlds, altitude milestones, science data, closing on a target, impact imminent, crash or touchdown.
- **AI radio lines** (optional): each event becomes one or two radio-style sentences in a persona you pick (Calm Flight Director or Panicking Intern). The AI only gets the event and a few real numbers, and any line with a number or name that is not in the data is thrown away.
- **A mission controller that knows the flight:** crew names and experience, the ship's size and weight, the launch site, the world, your target, electric charge and delta-v, read from kRPC about every two seconds.
- **Voice** (CPU only): Kokoro, with Piper and the Windows voice as fallbacks. A radio effect (squelch click, thin band, static, end beep), an optional Kerbal mode (higher pitch plus made-up radio chatter and chirps), mute.
- **Debrief:** a spoken 20 to 40 second summary with a verdict, shown as a card and saved in the `missions` folder.
- **Mission notes:** background you type for each mission ("a big satellite, going to Duna to land a rover") that mission control uses sparingly.

![The JebCom dashboard: attitude gauge, altitude tape, staging stack and telemetry readouts](docs/dashboard.png)

## You need

- Windows 10 or 11
- KSP 1 (1.12.5, Steam) with the [kRPC 0.8.0](https://krpc.github.io/krpc/0.8.0/getting-started.html) mod. Install it with CKAN (search `kRPC`) or copy its `GameData` folder into the game. KSP 2 is not supported.
- Nothing else by hand: `setup.bat` installs [uv](https://docs.astral.sh/uv/) and a private Python 3.12 for the project. Your system Python is not touched.
- Optional, for AI radio lines: an API key for a cheap cloud model (DeepSeek, Google Gemini, OpenAI, xAI, Anthropic or any OpenAI-compatible service), or a small local model in LM Studio or Ollama.

## Quick start

1. Double-click `setup.bat` once. It creates the environment, installs the packages and downloads the voice models (about 400 MB).
2. Double-click `run.bat`. The dashboard opens at http://127.0.0.1:7865. Keep the black window open; close it to stop JebCom.
3. Mock mode is on by default: press **Restart** to replay a launch, or choose the Crash scenario. Unmute if you want to hear it.
4. For a real flight: start KSP, load a save, put a ship on the pad (or fly), confirm the kRPC window shows the TCP/IP server running on port 50000, then turn Mock mode off in the dashboard.
5. For AI radio lines, open **Voice & AI**, pick a provider, paste its key and set a spend cap.

After changing any Python file, close the `run.bat` window and start it again.

## The Mission Log and events

The log writes one plain line per event with the time since liftoff, then the AI's radio line under it when there is one. The lines are written by code, never by an AI. The log clears when you start a new launch. Every threshold (low-fuel percentage, tumble rate, crash speed, milestone altitudes and so on) is listed under `events:` in `config.example.yaml`; copy the ones you want to change into your `config.yaml`.

## AI radio lines

![The Mission Log with the End flight button and mission notes, and the Voice & AI panel with voice, radio effect, Kerbal mode, provider, key, spend cap and idle chatter settings](docs/voice-and-ai.png)

- **Providers:** DeepSeek (default), Google Gemini, OpenAI, xAI, Anthropic, LM Studio, Ollama, or a custom OpenAI-compatible URL. Each provider keeps its own key, and a key is only ever sent to its own provider. Cheap presets: `deepseek-flash`, `gemini-3.5-flash-lite`, `gpt-6-luna`.
- **Spend cap:** JebCom stops calling when the next call could pass your cap, and the running total survives restarts (**Reset spend** starts a new budget). A cloud model that is not in the price table is never called until you enter its price.
- **Prices:** the default table is a reference copy from early December 2026. Providers change prices, and the cap is only as accurate as those numbers, so check your provider's pricing page and correct any row that has moved (Voice & AI, Prices).
- **Slow models:** if the banner says a model "took longer than N seconds", raise **Wait up to**, or pick a faster model. For `grok-4.3` you can set **Thinking** to Off (newer Grok models do not allow Off).
- **Local models:** free, but KSP with big texture mods can fill most of a 16 GB video card. Use a tiny 1.5 to 3 billion parameter model, or stay on the cloud. JebCom shows a warning when a local model is chosen while KSP is connected.
- **Safety:** the AI never sees raw telemetry. If its line contains a number, a unit or a name that is not in the data it was given, the line is discarded and the plain caption is spoken instead. If anything fails (no key, cap reached, timeout, server down) the plain caption is still logged and spoken.
- **Personas:** Calm Flight Director and Panicking Intern change the tone, never the numbers.

## Staying in step with the flight

- **Fast moments are told in the past tense, without stale numbers.** A spoken line reaches you several seconds after the event. While the ship is climbing, burning, tumbling or falling, mission control says what just happened ("we've just cleared the atmosphere") and leaves out the current altitude, speed and fuel. In slow moments (coasting in orbit) it still quotes numbers. A fast line that waited too long for its turn is dropped. The Mission Log always shows the full caption.
- **Crash awareness.** If the ship is still falling faster than 100 m/s within 2,500 m of the ground on a path that ends underground, mission control calls "impact imminent" and drops the trivia. When the flight ends (crash or landing), everything still waiting to be said is discarded and speech is cut, so it never talks over a wreck.
- **A discarded stage is not your ship.** If KSP briefly makes debris (or any other vessel) the active vessel, JebCom ignores it instead of logging your ship as crashed. It carries on with your ship when it comes back, and only switches to a new vessel if that vessel keeps flying and looks like your crewed capsule.
- **Science and docking.** Log lines when an experiment collects data or its data is cleared, and when you close to within 2 km of a targeted vessel.
- **Quiet moments only.** Idle chatter never happens during a burn, a spin, a hard g-load, a fast climb or fall, a crash approach or a docking approach.
- **Idle chatter:** after a quiet stretch (45 to 110 seconds) mission control makes an unprompted remark about the crew, the ship, the target, the world, a part on board or its manufacturer. It is only spoken if the AI wrote a good line. Subjects have cool-downs, and the ship's size and weight come up once per flight at most. Turn it off with the **Idle chatter** switch.
- **Lore:** `lore.yaml` holds short true notes about parts and worlds. kRPC cannot read the in-game part descriptions, so the notes are written by hand. Add your own; the file reloads while JebCom runs.
- **Mission notes:** the box under the Mission Log. Mission control sees it in about one call in five (never on fast moments) and is told not to recite it. The debrief sees it too but is told not to claim the goal was met unless the numbers show it. Press Clear when you start a different mission.

## The voice

Every event is spoken: the AI's radio line if there is one, otherwise the plain caption.

- **CPU only.** The main voice is Kokoro (default `bm_george`, British, speed 0.9, with pauses between sentences) on the CPU with four threads. If Kokoro cannot start, JebCom falls back to Piper, then the Windows voice, and the dashboard says why. Voice files are downloaded by `setup.bat`; run it again if they are missing.
- **Radio effect** (on by default): a click as the radio opens, a thin radio sound, light static (**Static** slider), and a short beep at the end.
- **Kerbal mode** (off by default): raises the pitch without speeding it up (**Pitch**), and adds made-up chatter and chirps between calls (**Babble**: off, rare, occasional, chatty). A real callout always cuts the chatter off at once.
- **Mute** silences everything. **Test voice** says a short radio check.
- **Words that sound wrong:** edit `pronunciations.yaml` and write the word the way it should sound. It reloads on the next spoken line.
- Callouts are spoken one at a time and never overlap. If many events arrive at once, the oldest waiting ones are dropped (they are still in the log).
- AllTalk is supported as an optional engine if it is already running on port 7851, but it is untested.

## The debrief

When a flight ends, mission control gives a short spoken debrief and shows it as a card under the dashboard: a verdict such as "Textbook ascent" or "The crew survived, the rocket did not", a few sentences with one or two highlights or mistakes, the key numbers and key moments.

![The debrief card after an orbital flight: verdict, spoken text, stats and key moments, with Play it again and Close buttons](docs/debrief.png)

- **When a flight ends:** a landing or splashdown, a crash, everyone aboard lost, a stable orbit held for a minute, or the **End flight** button. After a hard impact JebCom waits a few seconds before judging the crew: it only says they survived if the ship was still there with its crew counted. If the ship vanished, the debrief says the crew status is unknown. One debrief per flight.
- **Only real data:** crew names, the ship, key moments and the peaks JebCom measured itself (highest altitude, top speed, highest g-load, Max Q, apoapsis and periapsis, fuel and delta-v left, flight time). The AI's text goes through the same number, unit and name checks as the radio lines and gets a second try if it fails. A reply that reads out more than eight numbers is rejected.
- **No AI?** With no key, a reached cap, an offline AI or a reply that fails the checks, you get a plain debrief built from the numbers, and the card says why. It is spoken the same way and costs nothing.
- **Saved:** each flight goes into the `missions` folder as a dated `.json` file (the full log plus the debrief) and a readable `.md` file. **Past flights** on the dashboard lists them; click one to open it, **Play it again** speaks it.

## Files you can edit

| File | What it does |
|---|---|
| `config.yaml` | Your settings (copied from `config.example.yaml` by `setup.bat`). Holds your API keys, so it is never uploaded. Most of it can be changed in the dashboard. |
| `pronunciations.yaml` | Respellings for words the voice says wrongly. |
| `lore.yaml` | Short true notes about parts and worlds for idle chatter. |

## Troubleshooting

- **"Disconnected" or no vessel:** is KSP running and in a flight scene (the pad counts)? Is the kRPC TCP/IP server running on port 50000? Is kRPC 0.8.0 installed? An old client cannot talk to a 0.8 server. Check with `.\.venv\Scripts\python.exe tools\krpc_ping.py`.
- **A live number looks wrong:** run `.\.venv\Scripts\python.exe tools\krpc_probe.py` (read-only) and compare with what KSP shows.
- **No voice or a robotic voice:** run `setup.bat` again to download the voice models. If Kokoro says it cannot find eSpeak, install the [eSpeak NG](https://github.com/espeak-ng/espeak-ng/releases) MSI and set `PHONEMIZER_ESPEAK_LIBRARY` to `C:\Program Files\eSpeak NG\libespeak-ng.dll`.
- **Errors:** details are written to `data/jebcom.log`.
- **Port 7865 is busy:** close the other copy of JebCom, or start it by hand on another port (see `HANDOFF.md`).

## kRPC 0.8.0 note

Connect over TCP/IP on port 50000. Port 50001 is WebSockets, not a stream port, and old kRPC tutorials (0.7 and earlier) are wrong about this. kRPC 0.8.0 supports KSP 1.12.5 only; if KSP 1 is ever updated past that, kRPC may break. [Telemachus Reborn](https://github.com/TeaGuild/Telemachus-1) is a telemetry mod that exists as an alternative; JebCom does not use it.

## Known limits

- Tested with mock flights and a handful of live flights; not every KSP situation has been flown. Detection thresholds (crash speed, "impact imminent", fast moments) are starting values and may need tuning.
- A flight that ends in orbit on a world with no atmosphere (the Mun, Minmus) is not recognised as "in orbit" automatically; press **End flight**.
- There is no autopilot. JebCom only listens and talks.
- Switching vessels mid-flight is handled only for discarded stages and a capsule that becomes a new vessel.
- Spoken lines arrive a few seconds after the event (the AI call plus the voice); that is why fast moments avoid quoting numbers.
- Which parts and which manufacturer jokes get mentioned depends on `lore.yaml`, which is short.

## Development

Tests: `.\.venv\Scripts\python.exe -m pytest -q` (the suite includes real voice synthesis, which skips itself if the model files are missing). Architecture, design decisions and the kRPC pitfalls found along the way are in [`HANDOFF.md`](HANDOFF.md).

## License

JebCom is released under the [MIT License](LICENSE). The bundled fonts keep their own SIL Open Font License 1.1 (texts in `web/fonts/`), and the voice models that `setup.bat` downloads have their own licenses (Kokoro: Apache 2.0).

## Fan project

JebCom is a fan project, not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark. No official logos, Kerbal art, game textures or sounds are used. The gauges are drawn from scratch and all radio noise is generated in code.

## Credits

Built with Cursor. [kRPC](https://github.com/krpc/krpc) by djungelorm. Voice by [Kokoro](https://github.com/hexgrad/kokoro) (Apache 2.0) through [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), with [Piper](https://github.com/OHF-Voice/piper1-gpl) as a fallback. Pitch shifting by [librosa](https://librosa.org). Exo 2 by Natanael Gama and Share Tech Mono, both under the SIL Open Font License 1.1 (license texts are in `web/fonts/`).
