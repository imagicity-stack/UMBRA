# Umbra: project brief for Claude Code

Read this first. It is the full context of the project as of 18 December 2026.

## What Umbra is
Umbra ("Sees the shadow, not the person") is a privacy-first AI unit that detects violence and distress
in shared spaces (office corridors, hostels, school corridors) using a camera and microphone, and alerts
a responder within seconds. Built by The Elden Heights School (TEHS), Hazaribagh, Jharkhand, for
**Robotopia 1.0 on 13 January 2027**. Project lead: Dewesh Karan, Deputy Director, The Elden Heights School.
Partners: Elden AI and Robotics Committee (EARC), The Human Side.
Formerly called "Saheli Sense"; renamed to Umbra. Saheli Kiosk and Saheli Button are separate sister
products that keep the Saheli name.

## Non-negotiable design rules (never break these)
1. All AI runs on the device. No live video or audio ever leaves the unit.
2. Stick figures only (13 keypoints). No face images on any screen or alert. No face recognition, no emotion reading.
3. Last 10 minutes of video, audio and poses live in RAM only (`umbra/memory.py`). Never written to disk.
4. On Alert the memory is sealed (AES-256-GCM, key wrapped with RSA-3072). The device holds only the PUBLIC key.
5. The private key is split into two XOR shares for two different keyholders. Both are needed to open a record.
6. False alarm shreds the sealed record immediately. Unopened records auto-delete after 30 days unless on hold.
7. Access log is SHA-256 hash-chained and file-locked (`umbra/accesslog.py`). Every seal, shred, unseal and login is logged.
8. One signal type alone = Watch (no alert). Two different types within 5 s = Alert. Alert + distress word, 15 s of aggression, or no response in 60 s = Emergency.
9. Any cloud component may store alert metadata, heartbeats, hashes and already-encrypted sealed records. It must never hold keys, raw video, raw audio or faces.

## What is already built and tested (this repo)
- `umbra/` Python package: vision (MediaPipe Pose, tracker, strike/rush/fall rules, camera tamper),
  sound (YAMNet via MediaPipe, Vosk Hindi distress words, mic tamper), fusion, RAM memory, vault,
  hash-chained log, hub (incidents, escalation, follow-up sealing), Telegram alerts with Acknowledge /
  False alarm buttons and stick-figure replay GIF, Flask control-room dashboard (`umbra/static/index.html`),
  rehearsal mode (`umbra/simulate.py`).
- `tools/`: keygen (two shares), unseal (needs both shares, writes to log, rebuilds video.mp4), verify_log.
- `tests/test_core.py`: 10 tests, all passing. Run: `python -m unittest discover -s tests -v`
- Run rehearsal: `python tools/keygen.py` then `python -m umbra.main --simulate`, open http://localhost:8080
- **Not yet verified:** live camera and microphone path on real hardware (model downloads were blocked in the
  build environment). Models: `bash scripts/download_models.sh`.

## Hardware decisions (for the 3D-printed unit)
- Raspberry Pi 5 (8 GB) with official active cooler, 27 W USB-C supply, 64 GB A2 microSD.
- Camera: Raspberry Pi Camera Module 3 **Wide** (120°). Needs the Pi 5 adapter cable (22-pin 0.5mm to 15-pin 1mm,
  printed "CAMERA"), 300mm length. Config: `camera = "picamera"`.
- Microphone: INMP441 I2S MEMS module (bottom port). Wiring: BCLK GPIO18 (pin 12), LRCL GPIO19 (pin 35),
  DOUT GPIO20 (pin 38), L/R to GND, VDD 3.3V. Overlay in /boot/firmware/config.txt: `dtoverlay=googlevoicehat-soundcard`.
  Fallback if I2S fails after 2 days: mini USB mic hidden in the case.
- Buzzer, privacy LED (via 220 ohm resistor), lid tamper micro-switch: all on GPIO. No Arduino.
- Enclosure: PETG (not PLA), intake vents low and exhaust high, mic at the opposite end from the fan with a foam gasket,
  camera face tilted 15 to 20 degrees down, keyhole wall mounts, light pipe for the LED, buzzer grille, USB-C cutout.
- Later (pilot): optional ESP32 independent watchdog; NoIR Wide camera with IR LEDs for night.

## Decided next work (in this order)
1. **Hardware support in code**
   - `sound.device` config option to pick the I2S mic (ALSA device name or index) for sounddevice.
   - Lid tamper switch on a GPIO pin (gpiozero Button): opening the lid seals memory and raises a tamper alert.
   - Privacy LED on a GPIO pin: steady when running, blinking on Alert.
   - Tests for each, using fakes so tests run without a Pi.
2. **Umbra Cloud backend + monitoring app** (decisions already made by the project lead):
   - App type: installable web app (PWA) that works on Android, iPhone and laptops; push notifications with alarm sound.
     Note: iPhone web push only works after "Add to Home Screen" (iOS 16.4+).
   - Hosting: **Vercel** (Next.js app) + **Supabase** (Postgres, auth, storage), India region.
   - Login roles: **Admin only** for now (design the schema so Responder, Keyholder and Viewer roles can be added later).
   - Device auth: each Pi gets its own secret token; reject unknown devices.
   - Features: device registry, heartbeat every 30 s with offline alert, alert ingestion and escalation,
     upload of already-sealed records (cloud cannot decrypt), log-hash anchoring, live units page,
     incident screen with stick-figure replay + Acknowledge / False alarm, incident history with false-alarm rate per unit.
   - Keep Telegram alerts running in parallel as a fallback (the judge's phone at the expo uses Telegram).
   - Pi side: add a small client in `umbra/cloud.py` that sends heartbeats, incident events and sealed records;
     the unit must keep working fully if the cloud or internet is down.
   - Deadline: finished by **5 January 2027**, leaving the last week for rehearsal.
   - Needed from the project lead before deploying: Supabase project, subdomain (for example `umbra.eldenheights.org`,
     same Vercel setup as `robotopia.eldenheights.org`), admin email.
3. **Enclosure design**: parametric OpenSCAD file for the PETG case with exact cutouts for the Pi 5, Camera Module 3 Wide,
   INMP441 port, fan vents, buzzer, LED light pipe, lid switch and USB-C. Export STL.

## Schedule to Robotopia
- 20 Dec: confirm 4-student core team and mentor
- 22 Dec: order hardware
- 28 Dec: rehearsal mode running; live camera and mic working on the laptop
- 2 Jan: record choreographed test clips (written consent, mats, no real contact, teacher present)
- 5 Jan: cloud and app done
- 6 Jan: tune thresholds, measure detection rate and false alarms, Telegram bot ready
- 8 Jan: system on the Pi; buzzer, LED and tamper tested
- 10 Jan: EARC review and full rehearsal
- 13 Jan: Robotopia 1.0

## Honest limits to keep stating
- Movement detection is rules-based for now; a trained model comes in the pilot. Quote real measured accuracy only.
- Hindi distress words depend on the Vosk model vocabulary; test each word in the team's voices.
- Overwriting on SD cards cannot guarantee erasure; encryption is the real protection.
- A written legal opinion (DPDP Act 2023 and Rules 2025, POSH Act 2013) is required before any pilot outside TEHS.

## Secrets
Telegram token and chat ids live in `.env` (see `.env.example`), loaded by `umbra/config.py`. Never put secrets in
`config.toml` or commit them. Supabase keys for the cloud work go in `.env` too. The repo is
github.com/imagicity-stack/UMBRA.

## Style for any user-facing text
Plain, simple English. Never use the word "embrace" and never use the long dash character.
