# JebCom

An AI flight director for Kerbal Space Program 1. (Work in progress: Phase 4 of 6, plus a mission-briefing upgrade: telemetry dashboard, mock mode, flight event detection, AI-written radio lines that know the crew and ship, and a spoken radio voice.)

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

## kRPC 0.8.0 gotcha
Connect over TCP/IP on port 50000. Port 50001 is WebSockets, not a stream port. Old kRPC tutorials (0.7 and earlier) are wrong about this.
kRPC 0.8.0 supports KSP 1.12.5 only. KSP 2 is not supported. If KSP 1 ever updates past 1.12.5, kRPC may break.

## Not used, but it exists
Telemachus Reborn is a fallback telemetry mod. JebCom is built on kRPC.

## Fan project
JebCom is a fan project, not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark. No official logos, Kerbal art, or game assets are used. All gauges are drawn from scratch.

## Credits
Built with Cursor. kRPC by djungelorm. Exo 2 by Natanael Gama and Share Tech Mono, both under the SIL Open Font License 1.1 (license texts are in `web/fonts/`).
