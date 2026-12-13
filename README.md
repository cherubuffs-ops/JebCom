# JebCom

An AI flight director for Kerbal Space Program 1. (Work in progress: Phase 5 of 6, plus a mission-briefing upgrade: telemetry dashboard, mock mode, flight event detection, AI-written radio lines that know the crew and ship, a spoken radio voice, and a spoken debrief after each flight.)

![JebCom dashboard screenshot placeholder](web/screenshot.png)

## You need
- Windows
- KSP 1 (1.12.5, Steam) with the kRPC 0.8.0 mod (install with CKAN, search `kRPC`)
- Nothing else by hand: `setup.bat` installs uv and a private Python 3.12 for you

## Use it
1. Double-click `setup.bat` (once).
2. Double-click `run.bat`. The dashboard opens at http://127.0.0.1:7865.
3. Mock mode is on by default: it replays a scripted launch (or a crash) so you can test without KSP.
4. For a real flight: start KSP, load a save, put a ship on the pad, then turn Mock mode off in the dashboard.

## The Mission Log
The Mission Log on the dashboard writes one plain line for each flight event, with the time since liftoff: liftoff, max-Q, staging, MECO (main engine cutoff), SECO (second engine cutoff), low fuel, leaving the atmosphere, reentry, orbit achieved, tumble, and crash or touchdown. The lines are written by plain code, not by an AI. The log clears when you start a new launch. The limits (for example the low-fuel percentage and the tumble rate) are listed under `events:` in `config.example.yaml`; copy any you want to change into your `config.yaml`.

## AI radio lines (optional)
Under each event in the Mission Log, a cheap AI model can add a short radio-style line in a persona you pick (Calm Flight Director or Panicking Intern). The dashboard, mock mode and the plain captions work with no key at all.
- **Cloud (default):** pick a provider (DeepSeek, Google Gemini, OpenAI, xAI, Anthropic, or a custom OpenAI-compatible URL), paste its API key under Voice & AI, and set a **spend cap**. Cheap presets: `deepseek-flash`, `gemini-3.5-flash-lite`, `gpt-6-luna`. Each provider keeps its own key, and a key is only ever sent to its own provider. JebCom stops calling when the next call could pass the cap, and the running total is saved so restarting does not reset it. A model that is not in the price list is never called until you enter its price.
- **Slow models:** if the banner says a model "took longer than N seconds", raise **Wait up to** under Voice & AI, or pick a faster model. xAI Grok models think before answering; for `grok-4.3` you can set **Thinking** to Off (newer Grok models do not allow Off).
- **Local (optional):** LM Studio or Ollama. It costs nothing, but KSP with big texture mods already fills most of a 16 GB video card, so use a tiny 1.5 to 3 billion parameter model, or stay on the cloud. JebCom shows a warning when a local model is chosen while KSP is connected.
- **Safety:** the AI is only given the event and a few real numbers, never the raw telemetry. If its line contains a number that was not in the data, the line is thrown away and only the plain caption stays. If anything fails (no key, cap reached, timeout), the caption is still logged.
- **Prices:** the default price table is a reference copy from about early December 2026. Providers change prices, and the spend cap is only as accurate as those numbers, so check your provider's pricing page and correct any row that has moved (Voice & AI, Prices).
- Every event and radio line is also saved as a text file under `data/missions/`.

## A mission controller that knows the flight
JebCom also reads facts about your flight from kRPC (read-only, about every two seconds): who is aboard (name, job, stars, courage, veteran or badass, past flights), the ship's size and weight, the launch site, the world you are at, your current target, electric charge, and the log of what has just happened. The AI is given these as a briefing, so its lines can mention Jeb by name, the size of the stack, a target you set, and so on, without making things up (a line that names someone or something not in the data, or uses a number of the wrong kind, is thrown away).
- **More moments in the log:** an intro on the pad (ship, weight, crew), target set or changed, entering a new world's sphere of influence, altitude milestones (10, 25, 50, 100 km and up), apoapsis clearing the atmosphere, low electric charge, a hard g-load, crew lost, docking, and escape.
- **Variety:** the AI is shown its own recent lines and told not to repeat them, and each line gets a different style angle (a dry joke, a remark about a crew member, the ship's size, a crew member's past flights...).
- **Idle chatter:** when nothing has happened for a minute or so, mission control makes an unprompted remark about the crew, the ship, the target, the world or the flight. It only happens while the AI is working, and it is only spoken if the AI wrote a good line. Turn it off with the **Idle chatter** switch.
- JebCom only ever *reads* your target. It does not set targets or touch the controls.

## The voice
Every event is spoken: the AI's radio line if there is one, otherwise the plain caption. No key is needed.
- **Runs on the CPU only**, so it cannot take video memory away from KSP. The main voice is Kokoro (default `bm_george`, British, a little slow at speed 0.9, with pauses between sentences). If Kokoro cannot start, JebCom falls back to Piper, then the Windows voice, and the dashboard says why. Voice files are downloaded by `setup.bat`; if they are missing, run it again.
- **Radio effect** (on by default): a click as the radio opens, a thin radio sound, light static, and a short beep at the end. The **Static** slider sets the hiss. Turn it off to hear the plain voice.
- **Kerbal mode** (off by default): raises the voice pitch without speeding it up (**Pitch** slider), and adds made-up radio chatter and chirps between calls (**Babble**: off, rare, occasional, chatty). A real callout always cuts the chatter off at once, and the chatter never starts while a call is waiting.
- **Mute** silences everything, chatter included. **Test voice** says a short radio check.
- **Words that sound wrong** (for example Kerbin or apoapsis): edit `pronunciations.yaml` in the JebCom folder. Write the word the way it should sound. Changes apply on the next spoken line, no restart needed.
- Callouts are spoken one at a time and never overlap. If many events arrive at once, the oldest waiting ones are dropped, though they are still in the Mission Log.
- AllTalk is an optional extra voice engine, used only if it is already running on port 7851. It has not been tested.

## Staying in step with the flight
- **Fast moments are told in the past tense, without stale numbers.** A spoken line reaches you several seconds after the event. While the ship is climbing, burning, tumbling or falling, mission control says what just happened ("we've just cleared the atmosphere") and leaves out the ship's current altitude, speed and fuel, which would already be wrong. In slow moments (coasting in orbit, drifting in a sub-orbit) it still quotes numbers. A fast line that waited too long for its turn is dropped instead of spoken. The Mission Log always shows the full caption.
- **Crash awareness.** If the ship is still falling faster than 100 m/s within 2,500 m of the ground on a path that ends underground, mission control calls "impact imminent" and drops the trivia (power, milestones, chatter). When the flight ends (crash or landing), everything still waiting to be said is thrown away and speech is cut, so it does not talk over a wreck.
- **A discarded stage is not your ship.** If KSP briefly makes a piece of debris (or any other vessel) the active vessel, JebCom ignores it instead of logging your ship as crashed. It carries on with your ship when it comes back, and only switches to a new vessel if that vessel keeps flying and looks like your crewed capsule.
- **Science, docking, burns.** New log lines when an experiment collects data or its data is cleared (sent, dumped or reset), and when you close to within 2 km of a targeted vessel. There is no idle chatter during a burn, a spin, a hard g-load, a fast climb or fall through the air, a crash approach, or a docking approach.
- **Less repetition, more KSP.** The ship's size and weight are mentioned once per flight; every subject has a cool-down. Quiet-moment remarks now also use `lore.yaml`: a note about a part on your ship or its maker (for example Rockomax or Kerbodyne), or a fact about the world you are at or targeting, each told once per flight. kRPC cannot read the in-game part descriptions, so the notes in `lore.yaml` are written by hand and only hold plain facts; add your own favourites there (it reloads while running).
- **Mission notes.** The "Mission notes for mission control" box in the Mission Log panel is background you type for each mission, for example "a big satellite, going to Duna to land a rover". Mission control sees it in only about one call in five, never in fast moments, and is told not to recite it. The debrief sees it too, but is told not to claim the goal was met unless the numbers show it. Press Clear when you start a different mission.

## The debrief
When a flight ends, mission control gives a short spoken debrief (about 20 to 40 seconds) and shows it as a card under the dashboard: a verdict such as "Textbook ascent" or "The crew survived, the rocket did not", a few sentences with one or two highlights or mistakes, the key numbers, and the key moments.
- **When a flight ends:** a landing or splashdown, a crash, everyone aboard lost, a stable orbit held for a minute, or you press **End flight** (in the Mission Log panel). After a hard impact JebCom waits a few seconds before judging the crew: it only says they survived if the ship was still there with its crew counted. If the ship vanished, the debrief says the crew status is unknown. Only one debrief is made per flight.
- **Only real data:** the debrief uses the crew names, the ship, the key moments and the peaks JebCom measured itself (highest altitude, top speed, highest g-load, Max Q, apoapsis and periapsis, fuel and delta-v left, flight time). The AI's text goes through the same number, unit and name checks as the radio lines, and is tried a second time if it fails. It is asked to pick only the few most telling numbers (a reply that reads out more than eight is rejected) and to sound like a plain, dry flight director, not a list of statistics.
- **No AI?** With no key, a reached spend cap, an AI that is offline, or a reply that fails the checks, you get a plain debrief built from the numbers, and the card says why. It is spoken the same way. It costs nothing.
- **Saved:** every flight is saved in the `missions` folder as a dated `.json` file (the full log plus the debrief) and a `.md` file you can open and read. **Past flights** on the dashboard lists them; click one to open it, and **Play it again** speaks it. The `missions` folder is not uploaded to GitHub.
- A flight that ends in orbit on a world with no atmosphere (for example the Mun) is not detected as "in orbit"; press **End flight** there.

## kRPC 0.8.0 gotcha
Connect over TCP/IP on port 50000. Port 50001 is WebSockets, not a stream port. Old kRPC tutorials (0.7 and earlier) are wrong about this.
kRPC 0.8.0 supports KSP 1.12.5 only. KSP 2 is not supported. If KSP 1 ever updates past 1.12.5, kRPC may break.

## Not used, but it exists
Telemachus Reborn is a fallback telemetry mod. JebCom is built on kRPC.

## Fan project
JebCom is a fan project, not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark. No official logos, Kerbal art, or game assets are used. All gauges are drawn from scratch.

## Credits
Built with Cursor. kRPC by djungelorm. Exo 2 by Natanael Gama and Share Tech Mono, both under the SIL Open Font License 1.1 (license texts are in `web/fonts/`).
