"""Voice: always-listening with a wake word ("Mars, …"), local Whisper speech-to-text,
and macOS `say` for replies.

Privacy: audio is turned into text on your Mac. Anything that doesn't start with the
wake word (or come right after Aria's reply, as a follow-up) is thrown away.
"""
from __future__ import annotations

import collections
import queue
import re
import shutil
import subprocess
import threading
import time

import numpy as np

FILLERS = ("hey", "hi", "ok", "okay", "yo", "so", "um", "uh", "oh")
HALLUCINATIONS = {"thank you", "thanks for watching", "you", "bye", "thank you for watching",
                  "thanks", "okay", "hmm", "uh", "um"}


def clean_for_speech(text: str) -> str:
    text = re.sub(r"```.*?```", " (code shown on screen) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def wake_pattern(variants: list[str]) -> re.Pattern:
    names = "|".join(sorted((re.escape(v) for v in variants), key=len, reverse=True))
    fillers = "|".join(FILLERS)
    return re.compile(rf"^\W*(?:(?:{fillers})\W+){{0,2}}(?:{names})\b\W*(.*)$", re.I | re.S)


def parse_wake(text: str, pattern: re.Pattern) -> str | None:
    """Return the command after the wake word ('' if only the wake word), or None."""
    m = pattern.match(text.strip())
    return None if m is None else m.group(1).strip()


class Segmenter:
    """Energy-based voice activity detection: feed 30 ms frames, get whole utterances back."""

    def __init__(self, rate: int = 16000, frame_s: float = 0.03, start_ratio: float = 3.0,
                 min_level: float = 0.006, end_silence_s: float = 0.8, max_s: float = 20.0,
                 min_s: float = 0.4, pre_roll_s: float = 0.3):
        self.rate, self.frame_s = rate, frame_s
        self.start_ratio, self.min_level = start_ratio, min_level
        self.end_frames = int(end_silence_s / frame_s)
        self.max_samples, self.min_samples = int(max_s * rate), int(min_s * rate)
        self.pre = collections.deque(maxlen=max(1, int(pre_roll_s / frame_s)))
        self.floor = min_level / start_ratio
        self.reset()

    def reset(self) -> None:
        self.active, self.buf, self.silent, self.loud = False, [], 0, 0
        self.pre.clear()

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        rms = float(np.sqrt(np.mean(np.square(frame, dtype=np.float64)))) if frame.size else 0.0
        threshold = max(self.min_level, self.floor * self.start_ratio)
        if not self.active:
            self.floor = 0.95 * self.floor + 0.05 * min(rms, threshold)  # track background noise
            self.pre.append(frame)
            self.loud = self.loud + 1 if rms > threshold else 0
            if self.loud >= 2:
                self.active, self.buf, self.silent = True, list(self.pre), 0
            return None
        self.buf.append(frame)
        self.silent = self.silent + 1 if rms < threshold * 0.7 else 0
        total = sum(len(b) for b in self.buf)
        if self.silent >= self.end_frames or total >= self.max_samples:
            audio = np.concatenate(self.buf)
            self.reset()
            return audio if audio.size >= self.min_samples else None
        return None


class Voice:
    SAMPLE_RATE = 16000

    def __init__(self, cfg: dict):
        self.cfg = cfg["voice"]
        self._model = None
        self._parakeet = None
        self._kokoro = None
        self._speaker: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.stt_engine = self.cfg.get("stt_engine", "whisper")
        self.tts_engine = self.cfg.get("tts_engine", "say")

    # ---- speech-to-text engines -------------------------------------------------
    def _parakeet_text(self, audio: np.ndarray) -> str:
        """NVIDIA Parakeet via MLX: much faster than Whisper on Apple Silicon."""
        import os
        import tempfile
        import wave

        if self._parakeet is None:
            from parakeet_mlx import from_pretrained

            print("(loading Parakeet speech model — first time downloads it)")
            self._parakeet = from_pretrained(self.cfg.get("parakeet_model", "mlx-community/parakeet-tdt-0.6b-v3"))
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(self.SAMPLE_RATE)
                w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
            return (self._parakeet.transcribe(path).text or "").strip()
        finally:
            os.remove(path)

    def _whisper(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            print("(loading speech model — first time takes a minute)")
            self._model = WhisperModel(self.cfg["whisper_model"], device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size < self.SAMPLE_RATE // 3:
            return ""
        with self._lock:
            if self.stt_engine == "parakeet":
                try:
                    return self._parakeet_text(audio)
                except Exception as e:  # not installed / not Apple Silicon: fall back
                    print(f"(Parakeet unavailable: {str(e)[:80]} — using Whisper)")
                    self.stt_engine = "whisper"
            model = self._whisper()
            kwargs = dict(language="en", vad_filter=True, beam_size=1)
            try:
                segments, _ = model.transcribe(audio, hotwords=self.cfg.get("wake_word", ""), **kwargs)
            except TypeError:  # older faster-whisper without hotwords
                segments, _ = model.transcribe(audio, **kwargs)
            return " ".join(s.text.strip() for s in segments).strip()

    # push-to-talk (used when always-listening is off)
    def listen(self) -> str:
        import sounddevice as sd

        chunks = []
        print("🎙  Listening… press Enter when you're done.")
        with sd.InputStream(samplerate=self.SAMPLE_RATE, channels=1, dtype="float32",
                            callback=lambda d, *_: chunks.append(d.copy())):
            input()
        return self.transcribe(np.concatenate(chunks)[:, 0]) if chunks else ""

    def is_speaking(self) -> bool:
        return bool(self._speaker and self._speaker.poll() is None)

    def stop_speaking(self) -> None:
        if self.is_speaking():
            self._speaker.terminate()

    def _kokoro_speak(self, spoken: str) -> bool:
        """Kokoro (82M) via MLX: a far more natural voice than `say`, still fully local."""
        import os
        import tempfile

        if self._kokoro is None:
            from kokoro_mlx import KokoroTTS

            self._kokoro = KokoroTTS.from_pretrained()
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            self._kokoro.save(spoken, path, voice=self.cfg.get("kokoro_voice", "bf_emma"))
        except TypeError:  # older kokoro-mlx without the voice argument
            self._kokoro.save(spoken, path)
        self._speaker = subprocess.Popen(["afplay", path], stderr=subprocess.DEVNULL)
        threading.Thread(target=lambda p=self._speaker: (p.wait(), os.remove(path)), daemon=True).start()
        return True

    def speak(self, text: str) -> None:
        self.stop_speaking()
        spoken = clean_for_speech(text)
        if len(spoken) > 1200:
            spoken = spoken[:1200].rsplit(".", 1)[0] + ". The rest is on screen."
        if self.tts_engine == "kokoro":
            try:
                if self._kokoro_speak(spoken):
                    return
            except Exception as e:
                print(f"(Kokoro voice unavailable: {str(e)[:80]} — using the Mac voice)")
                self.tts_engine = "say"
        if not shutil.which("say"):
            return
        cmd = ["say", "-r", str(self.cfg["tts_rate"])]
        if self.cfg.get("tts_voice"):
            cmd += ["-v", self.cfg["tts_voice"]]
        self._speaker = subprocess.Popen(cmd + [spoken], stderr=subprocess.DEVNULL)


class BackgroundListener:
    """Keeps the mic open, cuts speech into utterances, and passes on only what's meant for Aria."""

    FRAME = 480  # 30 ms at 16 kHz

    def __init__(self, voice: Voice, events: queue.Queue, cfg: dict, log=print):
        vcfg = cfg["voice"]
        self.voice, self.events, self.log = voice, events, log
        self.pattern = wake_pattern([vcfg["wake_word"]] + list(vcfg.get("wake_variants", [])))
        self.follow_up_s = float(vcfg.get("follow_up_seconds", 8))
        self.segmenter = Segmenter()
        self.segments: queue.Queue = queue.Queue(maxsize=20)
        self.muted = False
        self.follow_up_until = 0.0
        self._follow_pending = False
        self._stream = None
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._work, daemon=True)

    def start(self) -> None:
        import sounddevice as sd

        self._stream = sd.InputStream(samplerate=Voice.SAMPLE_RATE, channels=1, dtype="float32",
                                      blocksize=self.FRAME, callback=self._on_audio)
        self._stream.start()
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
        if self._stream:
            self._stream.stop()
            self._stream.close()

    def toggle_mute(self) -> bool:
        self.muted = not self.muted
        self.segmenter.reset()
        return self.muted

    def arm_follow_up(self) -> None:
        """Allow one follow-up without the wake word, starting when Aria stops talking."""
        self._follow_pending = True

    def _on_audio(self, indata, _frames, _time, _status) -> None:
        if self.muted or self.voice.is_speaking():  # don't listen to ourselves
            self.segmenter.reset()
            return
        if self._follow_pending:
            self.follow_up_until = time.time() + self.follow_up_s
            self._follow_pending = False
        seg = self.segmenter.feed(indata[:, 0].copy())
        if seg is not None:
            try:
                self.segments.put_nowait((seg, time.time()))
            except queue.Full:
                pass

    def handle_text(self, text: str, heard_at: float) -> None:
        """Decide what to do with one transcribed utterance (separate for testing)."""
        if not text:
            return
        cmd = parse_wake(text, self.pattern)
        if cmd is None:
            in_window = heard_at <= self.follow_up_until
            meaningful = len(text.split()) >= 2 and text.lower().strip(" .!?") not in HALLUCINATIONS
            if not (in_window and meaningful):
                return  # not for us: discard
            cmd = text
        self.follow_up_until = 0.0
        if cmd == "":
            self.voice.speak("Yes?")
            self.arm_follow_up()
            return
        self.events.put(("voice", cmd))

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                seg, heard_at = self.segments.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle_text(self.voice.transcribe(seg), heard_at)
            except Exception as e:  # keep listening whatever happens
                self.log(f"(voice error: {e})")
