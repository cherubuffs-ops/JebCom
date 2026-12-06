# JebCom

An AI flight director for Kerbal Space Program 1. (Work in progress: Phase 2 of 6, telemetry dashboard, mock mode and flight event detection. No voice or AI callouts yet.)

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

## kRPC 0.8.0 gotcha
Connect over TCP/IP on port 50000. Port 50001 is WebSockets, not a stream port. Old kRPC tutorials (0.7 and earlier) are wrong about this.
kRPC 0.8.0 supports KSP 1.12.5 only. KSP 2 is not supported. If KSP 1 ever updates past 1.12.5, kRPC may break.

## Not used, but it exists
Telemachus Reborn is a fallback telemetry mod. JebCom is built on kRPC.

## Fan project
JebCom is a fan project, not affiliated with, endorsed by, or sponsored by Private Division, Take-Two Interactive, or Squad. Kerbal Space Program is their trademark. No official logos, Kerbal art, or game assets are used. All gauges are drawn from scratch.

## Credits
Built with Cursor. kRPC by djungelorm. Exo 2 by Natanael Gama and Share Tech Mono, both under the SIL Open Font License 1.1 (license texts are in `web/fonts/`).
