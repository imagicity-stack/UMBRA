# Umbra: working prototype

**Sees the shadow, not the person.** A privacy-first AI unit that watches movement and listens for distress, keeps the last 10 minutes in RAM only, and seals that memory in a two-key encrypted vault the moment violence is detected.

Built for **Robotopia 1.0** (13 January 2027) by The Elden Heights School, Elden AI and Robotics Committee (EARC) and The Human Side.

---

## What it does

| Part | What happens |
| --- | --- |
| **Camera → stick figures** | MediaPipe Pose turns every person into 13 body points. Faces are never kept. |
| **Movement rules** | Flags a **strike** (fast wrist near another person), a **rush** (two people closing in fast) and a **fall** (hips drop, body goes horizontal). |
| **Sound** | YAMNet listens for screams, shouts, crying, slaps, crashes, breaking glass. |
| **Distress words** | Vosk (offline, Hindi) listens ONLY for: बचाओ, बचा लो, छोड़ो, छोड़ दो, मत मारो, हेल्प, मदद. |
| **Fusion engine** | One signal alone = **Watch** (no alert). Two different signals within 5 s = **Alert**. Alert + distress word, or 15 s of aggression = **Emergency**. |
| **10-minute memory** | Video, audio and stick figures of the last 10 minutes, held in RAM only. Overwrites itself every second. Wiped when power is cut. |
| **Sealed vault** | On Alert, the 10 minutes are encrypted (AES-256-GCM, key wrapped with RSA-3072). The device holds only the public key, so it cannot open its own records. The minute after the alert is sealed too (part B). |
| **Two-key opening** | The private key is split into two shares for two different people. Both are needed. |
| **Responder alert** | Telegram message with a **30-second stick-figure replay GIF** and **Acknowledge / False alarm** buttons. |
| **False alarm** | Shreds the sealed record immediately. |
| **Escalation** | No response in 60 s → second responder is alerted, level becomes Emergency. |
| **Tamper alert** | Camera covered or unplugged, or microphone dead → alert and seal. |
| **Access log** | Every seal, alert, acknowledge, shred and unseal is logged. Each entry is hash-chained to the one before, so edits or deletions are detected. |
| **Dashboard** | Live control room in the browser: stick figures, meters, signal timeline, memory gauge, vault, access log. Never shows camera images. |

---

## Quick start: rehearsal mode on any laptop (5 minutes, no camera needed)

Needs **Python 3.11 or 3.12**.

```bash
cd umbra
python -m venv .venv
# Windows:  .venv\Scripts\activate        Mac/Linux:  source .venv/bin/activate
pip install -r requirements.txt

python tools/keygen.py --holder-a IC_Head --holder-b NGO_Partner
python -m umbra.main --simulate
```

Open **http://localhost:8080**. The purple **SIMULATION** bar at the bottom plays scenes:

| Button | What judges see | Expected level |
| --- | --- | --- |
| 🚶 Normal | Two people walk | Calm |
| 📺 TV fight | Loud fight sound, nobody moves | **Watch only, no alert** (the smart part) |
| 🫸 Push | Rush, push, fall, no sound | Watch |
| 🗣️ "Bachao" | A distress word alone | Watch |
| ⚠️ Real incident | Push + scream + "bachao" | **Emergency**, memory sealed, alert sent |
| 🥊 Long fight | 18 seconds of blows | **Emergency** by sustained aggression |
| 🙈 Cover camera | Camera blacked out | **Tamper alert**, memory sealed |

Then press **False alarm** on an incident and watch the vault record get stamped SHREDDED.

Rehearsal mode runs the real tracker, movement scorer, tamper check, fusion engine, memory, vault, log and alerts. Only the camera and microphone are replaced.

---

## Live mode: real camera and microphone

1. **Download the models** (about 60 MB):
   * Mac/Linux/Pi: `bash scripts/download_models.sh`
   * Windows: download these three into the `models` folder (unzip the third one there):
     * https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task
     * https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite
     * https://alphacephei.com/vosk/models/vosk-model-small-hi-0.22.zip
2. Plug in a **USB webcam** and a **USB microphone**.
3. Run `python -m umbra.main` and open http://localhost:8080.
4. Point the camera so a TV is not in view, or mark the TV in `exclude_zones` in `config.toml`.

Flags: `--no-words` (skip the word spotter), `--no-sound`, `--no-vision`, `--port 9000`.

### Telegram alerts (judge's phone buzzes)
1. On Telegram, message **@BotFather**, send `/newbot`, copy the token.
2. Each responder sends any message to the new bot.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy each `chat` → `id`.
4. Copy `.env.example` to `.env` and fill in the token and both chat ids. `.env` is ignored by git, so secrets never reach GitHub.

Without Telegram, alerts print in the terminal and the dashboard buttons still work.

### Raspberry Pi 5
```bash
sudo apt install -y libportaudio2 python3-picamera2 python3-gpiozero
python3 -m venv --system-site-packages .venv && source .venv/bin/activate
pip install -r requirements.txt
```
Use `camera = "picamera"` in `config.toml` for the Camera Module, or keep `"usb"` for a webcam. A buzzer on a GPIO pin: set `buzzer_gpio`. Open the dashboard from any phone or laptop on the same WiFi at `http://<pi-ip>:8080`.

---

## Opening a sealed record (only with both keyholders)

```bash
python tools/unseal.py vault/<record>.sealed  IC_Head.share  NGO_Partner.share \
       --by "IC Head + NGO Partner" --reason "Complaint 01/2027"
```
Produces `video.mp4`, `audio.wav`, all frames, the stick-figure data and the signal list. The opening is written into the access log.

Check the log was never edited: `python tools/verify_log.py`

**After keygen:** copy each `.share` file to a separate pen drive, give them to the two keyholders, then **delete the shares from the device**. Keep only `keys/vault_public.pem` on the unit.

---

## Tuning (all in `config.toml`)

| Setting | Raise it if… | Lower it if… |
| --- | --- | --- |
| `strike_speed` | Dancing or waving triggers strikes | Real blows are missed |
| `rush_speed` | People hurrying past trigger rushes | Pushes are missed |
| `fall_drop` | Sitting down triggers falls | Falls are missed |
| `sound.threshold` | Normal noise triggers sound events | Screams are missed |
| `fusion.window_s` | Unrelated signals combine into alerts | Real incidents stay at Watch |

Run the tests after any change: `python -m unittest discover -s tests -v`

---

## Project map (who owns what)

| File | Student role |
| --- | --- |
| `umbra/vision.py`, `umbra/skeleton.py` | Vision lead: pose, tracker, movement rules, camera tamper |
| `umbra/sound.py` | Sound lead: YAMNet sound events, distress words, mic tamper |
| `umbra/fusion.py`, `umbra/hub.py`, `umbra/alerts.py` | Systems lead: decisions, incidents, escalation, Telegram |
| `umbra/memory.py`, `umbra/vault.py`, `umbra/accesslog.py` | Systems lead: 10-minute RAM memory, vault, hash-chained log |
| `umbra/static/index.html`, `umbra/simulate.py` | Story lead: dashboard and rehearsal scenes |
| `tools/` | Keygen, unseal, log verification |
| `tests/test_core.py` | 10 tests covering memory, vault, two-key opening, shredding, log chain, fusion and detection |

---

## Honest limits (say these to the judges before they ask)

* **Movement rules, not a trained model yet.** Strike, rush and fall come from measured speeds and angles. Before Robotopia, record choreographed clips, measure the detection rate and false alarms, and quote the real numbers. A trained model replaces the rules in the campus pilot.
* **The live camera and microphone path has to be tested on your hardware.** Rehearsal mode and all core logic are tested; model download and live sensors must be checked on the school laptop and the Pi in week 1.
* **Distress words depend on the Hindi model's vocabulary.** Test each word in your own voices. Khortha words need volunteer recordings later.
* **Shredding on SD cards.** Flash storage can keep old copies of overwritten blocks. The real protection is encryption: a shredded record was never readable without both keys anyway.
* **Raspberry Pi speed.** Pose plus sound plus words is heavy for a Pi. If it lags, run the demo on the laptop and show the Pi as the hardware unit, or use `--no-words` on the Pi.
* **Not legal advice.** Before any pilot outside TEHS, get the written legal opinion listed in the project plan.
