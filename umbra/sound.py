"""Microphone, sound-event detection (YAMNet) and the distress-word spotter.

Audio is kept in the 10-minute RAM memory. The sound model only outputs labels
such as "Screaming" or "Shatter"; it does not understand speech. The word
spotter only listens for a short list of distress words, nothing else.
"""

from __future__ import annotations

import json
import queue
import threading
import time

import numpy as np


class WordSpotter:
    """Offline distress-word detection with Vosk, limited to a fixed word list."""

    def __init__(self, model_dir: str, words: list[str], rate: int = 16000):
        import vosk

        vosk.SetLogLevel(-1)
        self.words = words
        self.model = vosk.Model(model_dir)
        grammar = json.dumps(words + ["[unk]"], ensure_ascii=False)
        self.rec = vosk.KaldiRecognizer(self.model, rate, grammar)
        self.last_hit = 0.0

    def feed(self, pcm: bytes) -> str | None:
        if self.rec.AcceptWaveform(pcm):
            text = json.loads(self.rec.Result()).get("text", "")
        else:
            text = json.loads(self.rec.PartialResult()).get("partial", "")
        if not text:
            return None
        for w in self.words:
            if w in text and time.time() - self.last_hit > 2.0:
                self.last_hit = time.time()
                self.rec.Reset()
                return w
        return None


class SoundSensor(threading.Thread):
    def __init__(self, cfg, hub, use_words: bool = True):
        super().__init__(daemon=True, name="sound")
        self.cfg, self.hub = cfg, hub
        self.rate = int(cfg["memory"]["audio_rate"])
        self.q: queue.Queue = queue.Queue(maxsize=200)
        self.stop_flag = threading.Event()
        self.use_words = use_words and cfg["words"]["enabled"]
        s = cfg["sound"]
        self.danger = set(s["danger_classes"])
        self.threshold = float(s["threshold"])
        self.last_fire: dict[str, float] = {}

    def _callback(self, indata, frames, time_info, status):
        try:
            self.q.put_nowait((time.time(), bytes(indata)))
        except queue.Full:
            pass

    def run(self):
        import sounddevice as sd
        from mediapipe.tasks.python import BaseOptions
        from mediapipe.tasks.python import audio as mpa
        from mediapipe.tasks.python.components.containers import AudioData
        from .config import resolve

        opts = mpa.AudioClassifierOptions(
            base_options=BaseOptions(model_asset_path=str(resolve(self.cfg["sound"]["model"]))),
            running_mode=mpa.RunningMode.AUDIO_CLIPS,
            max_results=5,
        )
        classifier = mpa.AudioClassifier.create_from_options(opts)

        spotter = None
        if self.use_words:
            try:
                spotter = WordSpotter(str(resolve(self.cfg["words"]["model_dir"])), self.cfg["words"]["words"], self.rate)
                self.hub.log.append("word_spotter_started", words=len(self.cfg["words"]["words"]))
            except Exception as exc:  # model missing is not fatal
                self.hub.log.append("word_spotter_unavailable", detail=str(exc)[:120])

        window = np.zeros(self.rate, dtype=np.float32)  # last 1 second
        since_classify = 0
        silent_since = None
        silence_limit = float(self.cfg["tamper"]["mic_silence_seconds"])

        with sd.RawInputStream(samplerate=self.rate, channels=1, dtype="int16",
                               blocksize=self.rate // 4, callback=self._callback):
            self.hub.log.append("microphone_started", rate=self.rate)
            while not self.stop_flag.is_set():
                try:
                    t, pcm = self.q.get(timeout=0.5)
                except queue.Empty:
                    continue
                self.hub.memory.add_audio(t, pcm)
                samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0

                # microphone unplugged or muted: perfect digital silence
                if np.all(samples == 0):
                    silent_since = silent_since or t
                    if t - silent_since > silence_limit:
                        self.hub.tamper("microphone", "microphone silent or disconnected")
                        silent_since = t
                else:
                    silent_since = None

                window = np.concatenate([window[len(samples):], samples])
                since_classify += len(samples)
                top_label, top_score = "", 0.0
                if since_classify >= self.rate // 2:
                    since_classify = 0
                    results = classifier.classify(AudioData.create_from_array(window, self.rate))
                    for r in results:
                        for c in r.classifications[0].categories:
                            if c.score > top_score:
                                top_label, top_score = c.category_name, c.score
                            if c.category_name in self.danger and c.score >= self.threshold:
                                if t - self.last_fire.get(c.category_name, 0) > 1.0:
                                    self.last_fire[c.category_name] = t
                                    self.hub.signal("sound", c.category_name, c.score, "heard")
                    self.hub.update_sound(min(1.0, rms * 6), top_label, top_score)
                else:
                    self.hub.update_sound(min(1.0, rms * 6), None, None)

                if spotter:
                    word = spotter.feed(pcm)
                    if word:
                        self.hub.signal("words", word, 1.0, "distress word")
        classifier.close()
