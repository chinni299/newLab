"""
core/wake_word.py — Local offline wake-word detection for C.H.I.N.N.U OS ("Chinnu").

Backends (in auto priority):
  1. Picovoice Porcupine (`pvporcupine`) when PICOVOICE_ACCESS_KEY + custom .ppn
     keyword file (PICOVOICE_KEYWORD_PATH or config/chinnu_windows.ppn) are set.
  2. `openwakeword` ONNX model if installed and downloaded locally.
  3. Adaptive VAD + `faster-whisper` (`tiny`, CPU `int8`) with fuzzy Telugu /
     Tenglish / English matching for "Chinnu" / "Hey Chinnu" / "చిన్ను".

Design goals:
  - Runs 100% locally in Idle/Sleeping state; NO audio ever leaves the machine.
  - Non-blocking `feed(indata)` copies frames into a bounded queue + 2s pre-roll
    PCM ring buffer so "Chinnu, volume penchu" works in one breath.
  - Ignores detections when Chinnu itself is speaking (`is_speaking_fn`).
  - Plays a soft non-blocking dual-tone wake chime on detection.
"""
from __future__ import annotations

import collections
import difflib
import os
import queue
import re
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from typing import Callable

from core.settings_manager import BASE_DIR, load_settings

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env", override=False)
except Exception:
    pass

WAKE_MODEL = "hey_jarvis"
DEFAULT_THRESHOLD = 0.55
SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2

_WAKE_PATTERNS_RE = re.compile(
    r"^\s*(?:hey|hi|hello|ok|okay|oye|arey|orey|oh|హే|హాయ్|ఒరేయ్|అరే)?\s*"
    r"(chinnu|chinu|chinna|chinnuu|cheenu|chino|chinno|shinnu|jinnu|చిన్ను|చిన్నూ)\b[\s,!?.:-]*(.*)$",
    re.IGNORECASE | re.UNICODE,
)

_WAKE_VARIANTS = (
    "chinnu",
    "chinu",
    "chinna",
    "cheenu",
    "chinnuu",
    "chino",
    "chinno",
    "shinnu",
    "chin you",
    "చిన్ను",
    "చిన్నూ",
)

_SLEEP_PHRASES = (
    "thanks chinnu",
    "thank you chinnu",
    "thank u chinnu",
    "aipoyindi",
    "ayipoyindi",
    "ayipoindi",
    "chalu chinnu",
    "chal chinnu",
    "bye chinnu",
    "go to sleep",
    "sleep chinnu",
    "paduko",
    "అయిపోయింది",
    "చాలు చిన్ను",
    "థాంక్స్ చిన్ను",
)


def _norm_text(text: str) -> str:
    txt = unicodedata.normalize("NFKC", text or "").strip().lower()
    txt = re.sub(r"[“”\"'`~•·]+", "", txt)
    txt = re.sub(r"\s+", " ", txt)
    return txt


def matches_wake_phrase(text: str) -> tuple[bool, str]:
    """
    Match spoken/transcribed text against Chinnu wake phrases in Telugu, Tenglish,
    or English, returning (matched, trailing_command).

    Example:
      "Chinnu, volume penchu" -> (True, "volume penchu")
      "చిన్ను టైం చెప్పు"      -> (True, "టైం చెప్పు")
      "Hey Chinu open YouTube" -> (True, "open youtube")
    """
    raw = (text or "").strip()
    if not raw:
        return False, ""

    # 1. Direct prefix regex (English / Tenglish / Telugu)
    m = _WAKE_PATTERNS_RE.match(raw)
    if m:
        tail = (m.group(2) or "").strip(" ,.!?:-")
        return True, tail

    norm = _norm_text(raw)
    words = [w.strip(".,!?;:-") for w in norm.split() if w.strip(".,!?;:-")]
    if not words:
        return False, ""

    # 2. Exact variant hit anywhere in the first 3 words
    for idx, w in enumerate(words[:3]):
        if w in _WAKE_VARIANTS:
            tail = " ".join(words[idx + 1 :]).strip()
            return True, tail

    # 3. Two-word split like "chin you" or "chi new" (check before single-token fuzzy)
    if len(words) >= 2:
        pair = f"{words[0]} {words[1]}"
        if pair in ("chin you", "chi new", "chin nu"):
            return True, " ".join(words[2:]).strip()

    # 4. Fuzzy token match on first 3 words (avoid English false positives like "china"/"chennai")
    _FALSE_FRIENDS = {"china", "chinese", "chennai", "channel", "change", "check", "choose"}
    for idx, w in enumerate(words[:3]):
        if w in _FALSE_FRIENDS or len(w) < 4:
            continue
        if difflib.SequenceMatcher(None, w, "chinnu").ratio() >= 0.78:
            tail = " ".join(words[idx + 1 :]).strip()
            return True, tail
        if difflib.SequenceMatcher(None, w, "చిన్ను").ratio() >= 0.75:
            tail = " ".join(words[idx + 1 :]).strip()
            return True, tail

    return False, ""


def is_sleep_command(text: str) -> bool:
    """True when user says 'thanks Chinnu', 'aipoyindi', 'sleep', etc."""
    norm = _norm_text(text)
    if not norm:
        return False
    if norm in ("sleep", "paduko", "stop listening", "ok bye", "bye"):
        return True
    return any(p in norm for p in _SLEEP_PHRASES)


def play_wake_chime() -> None:
    """Play a gentle rising dual-tone wake chime without blocking caller."""
    def _beep():
        try:
            import numpy as np
            import sounddevice as sd
            sr = 24000
            d1 = np.linspace(0, 0.085, int(sr * 0.085), endpoint=False, dtype=np.float32)
            d2 = np.linspace(0, 0.115, int(sr * 0.115), endpoint=False, dtype=np.float32)
            env1 = np.sin(np.pi * np.linspace(0, 1, d1.size, dtype=np.float32))
            env2 = np.sin(np.pi * np.linspace(0, 1, d2.size, dtype=np.float32))
            t1 = 0.16 * env1 * (np.sin(2 * np.pi * 523.25 * d1) + 0.35 * np.sin(2 * np.pi * 1046.5 * d1))
            t2 = 0.18 * env2 * (np.sin(2 * np.pi * 659.25 * d2) + 0.30 * np.sin(2 * np.pi * 1318.5 * d2))
            wave = np.concatenate([t1, np.zeros(int(sr * 0.015), dtype=np.float32), t2])
            sd.play(wave, samplerate=sr, blocking=True)
        except Exception:
            try:
                if sys.platform == "win32":
                    import winsound
                    winsound.Beep(587, 90)
                    winsound.Beep(784, 110)
            except Exception:
                pass
    threading.Thread(target=_beep, daemon=True, name="WakeChime").start()


def _porcupine_config() -> tuple[str, Path | None]:
    access_key = (os.getenv("PICOVOICE_ACCESS_KEY") or "").strip()
    kw_env = (os.getenv("PICOVOICE_KEYWORD_PATH") or "").strip()
    candidates = []
    if kw_env:
        p = Path(kw_env)
        candidates.append(p if p.is_absolute() else (BASE_DIR / p))
    candidates.extend([
        BASE_DIR / "config" / "chinnu_windows.ppn",
        BASE_DIR / "config" / "Chinnu_en_windows_v3_0_0.ppn",
        BASE_DIR / "config" / "chinnu.ppn",
    ])
    kw_path = next((c for c in candidates if c.is_file()), None)
    return access_key, kw_path


def _porcupine_ready() -> bool:
    try:
        import importlib.util
        if importlib.util.find_spec("pvporcupine") is None:
            return False
        key, kw = _porcupine_config()
        return bool(key and kw and kw.is_file())
    except Exception:
        return False


def _whisper_installed() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def is_installed() -> bool:
    """True if at least one local wake-word package is installed."""
    try:
        import importlib.util
        return any(
            importlib.util.find_spec(pkg) is not None
            for pkg in ("pvporcupine", "openwakeword", "faster_whisper")
        )
    except Exception:
        return False


def _openwakeword_ready() -> bool:
    try:
        import importlib.util
        if importlib.util.find_spec("openwakeword") is None:
            return False
        import openwakeword
        models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
        if not models_dir.is_dir():
            return False
        has_wake = (any(models_dir.glob(f"{WAKE_MODEL}*.onnx"))
                    or any(models_dir.glob(f"{WAKE_MODEL}*.tflite")))
        has_mel = (any(models_dir.glob("melspectrogram*.onnx"))
                   or any(models_dir.glob("melspectrogram*.tflite")))
        has_emb = (any(models_dir.glob("embedding_model*.onnx"))
                   or any(models_dir.glob("embedding_model*.tflite")))
        return bool(has_wake and has_mel and has_emb)
    except Exception:
        return False


def active_backend_name(preferred: str = "auto") -> str:
    pref = (preferred or "auto").strip().lower()
    if pref == "porcupine" and _porcupine_ready():
        return "porcupine"
    if pref == "openwakeword" and _openwakeword_ready():
        return "openwakeword"
    if pref == "whisper" and _whisper_installed():
        return "whisper"
    # auto priority: Porcupine (lightest) -> openWakeWord -> Whisper tiny int8 + VAD
    if _porcupine_ready():
        return "porcupine"
    if _openwakeword_ready():
        return "openwakeword"
    if _whisper_installed():
        return "whisper"
    return "none"


def is_ready() -> bool:
    """True if any local wake-word engine is ready to run offline."""
    pref = load_settings().get("wake_word", {}).get("engine", "auto")
    return active_backend_name(pref) != "none"


def install_and_download(logger: Callable[[str], None] = print) -> tuple[bool, str]:
    """Ensure a local wake-word backend is ready without downloading huge models."""
    try:
        if is_ready():
            b = active_backend_name(load_settings().get("wake_word", {}).get("engine", "auto"))
            return True, f"Wake word ready ({b})."
        logger("Wake word: checking faster-whisper (tiny int8)...")
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "faster-whisper"],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
            return False, f"pip install failed: {tail[0][:160]}"
        if is_ready():
            return True, "Wake word (VAD + faster-whisper tiny int8) ready."
        return False, "Wake word package could not be verified."
    except Exception as e:
        return False, f"setup error: {e}"


def benchmark_wake_backend() -> dict:
    """Quick CPU benchmark for currently available wake backends."""
    report = {
        "porcupine_configured": _porcupine_ready(),
        "openwakeword_ready": _openwakeword_ready(),
        "faster_whisper_installed": _whisper_installed(),
        "selected": active_backend_name("auto"),
    }
    if _whisper_installed():
        try:
            import numpy as np
            from faster_whisper import WhisperModel
            t0 = time.perf_counter()
            m = WhisperModel("tiny", device="cpu", compute_type="int8")
            t1 = time.perf_counter()
            audio = np.zeros(SAMPLE_RATE, dtype=np.float32)
            segs, _ = m.transcribe(audio, beam_size=1, vad_filter=False)
            list(segs)
            t2 = time.perf_counter()
            report["whisper_load_s"] = round(t1 - t0, 2)
            report["whisper_infer_1s_s"] = round(t2 - t1, 2)
        except Exception as e:
            report["whisper_error"] = str(e)
    return report


class WakeWordDetector:
    """
    Local wake-word engine + 2s PCM pre-roll buffer.

    on_detect signature:
      Can be zero-arg `fn()` OR `fn(trailing_text: str)`. Both are supported.
    """

    def __init__(
        self,
        on_detect: Callable[..., None],
        threshold: float | None = None,
        logger: Callable[[str], None] = print,
        backend: str | None = None,
        pre_roll_seconds: float | None = None,
        is_speaking_fn: Callable[[], bool] | None = None,
    ):
        cfg = load_settings().get("wake_word", {})
        self._on_detect = on_detect
        self._threshold = float(threshold if threshold is not None else cfg.get("sensitivity", DEFAULT_THRESHOLD))
        self._logger = logger
        self._preferred_backend = (backend or cfg.get("engine", "auto")).strip().lower()
        self._pre_roll_secs = max(0.5, float(pre_roll_seconds if pre_roll_seconds is not None else cfg.get("pre_roll_seconds", 2.0)))
        self._is_speaking_fn = is_speaking_fn

        self._queue: queue.Queue = queue.Queue(maxsize=80)
        self._pre_roll_lock = threading.Lock()
        self._max_preroll_bytes = int(SAMPLE_RATE * BYTES_PER_SAMPLE * self._pre_roll_secs)
        self._pre_roll_chunks: collections.deque[bytes] = collections.deque()
        self._pre_roll_bytes = 0

        self._thread: threading.Thread | None = None
        self._running = False
        self._ready = False
        self._active_backend = "none"
        self._last_trigger_ts = 0.0

        # Backend objects
        self._porcupine = None
        self._oww_model = None
        self._whisper_model = None

    @property
    def backend_name(self) -> str:
        return self._active_backend

    @property
    def ready(self) -> bool:
        return self._ready

    def get_pre_roll(self) -> bytes:
        """Return and keep recent ~2.0s PCM16LE audio bytes preceding wake."""
        with self._pre_roll_lock:
            return b"".join(self._pre_roll_chunks)

    def clear_pre_roll(self) -> None:
        with self._pre_roll_lock:
            self._pre_roll_chunks.clear()
            self._pre_roll_bytes = 0

    def _push_pre_roll(self, data_bytes: bytes) -> None:
        with self._pre_roll_lock:
            self._pre_roll_chunks.append(data_bytes)
            self._pre_roll_bytes += len(data_bytes)
            while self._pre_roll_bytes > self._max_preroll_bytes and self._pre_roll_chunks:
                dropped = self._pre_roll_chunks.popleft()
                self._pre_roll_bytes -= len(dropped)

    def _invoke_detect(self, trailing_text: str = "") -> None:
        now = time.monotonic()
        if (now - self._last_trigger_ts) < 2.2:
            return
        self._last_trigger_ts = now
        self._drain()
        try:
            import inspect
            sig = inspect.signature(self._on_detect)
            if len(sig.parameters) >= 1:
                self._on_detect(trailing_text)
            else:
                self._on_detect()
        except Exception as e:
            self._logger(f"Wake word: on_detect error — {e}")

    def start(self) -> bool:
        """Start the lightest available local backend on a background thread."""
        if self._running:
            return True

        chosen = active_backend_name(self._preferred_backend)
        if chosen == "porcupine":
            if self._init_porcupine():
                self._active_backend = "porcupine"
            else:
                chosen = "openwakeword" if _openwakeword_ready() else ("whisper" if _whisper_installed() else "none")

        if self._active_backend == "none" and chosen == "openwakeword":
            if self._init_openwakeword():
                self._active_backend = "openwakeword"
            else:
                chosen = "whisper" if _whisper_installed() else "none"

        if self._active_backend == "none" and chosen == "whisper":
            if self._init_whisper():
                self._active_backend = "whisper"

        if self._active_backend == "none":
            self._logger("Wake word: no local backend available.")
            self._ready = False
            return False

        self._running = True
        self._ready = True
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name=f"WakeWord-{self._active_backend}"
        )
        self._thread.start()
        self._logger(f"Wake word: active ({self._active_backend}), listening locally for 'Chinnu'.")
        return True

    def _init_porcupine(self) -> bool:
        try:
            import pvporcupine
            key, kw_path = _porcupine_config()
            if not key or not kw_path:
                return False
            self._porcupine = pvporcupine.create(
                access_key=key,
                keyword_paths=[str(kw_path)],
                sensitivities=[max(0.1, min(0.95, self._threshold))],
            )
            return True
        except Exception as e:
            self._logger(f"Wake word: Porcupine init failed ({e}); falling back.")
            self._porcupine = None
            return False

    def _init_openwakeword(self) -> bool:
        try:
            from openwakeword.model import Model
            self._oww_model = Model(wakeword_models=[WAKE_MODEL], inference_framework="onnx")
            return True
        except Exception as e:
            self._logger(f"Wake word: openWakeWord init failed ({e}); falling back.")
            self._oww_model = None
            return False

    def _init_whisper(self) -> bool:
        try:
            from faster_whisper import WhisperModel
            self._whisper_model = WhisperModel("tiny", device="cpu", compute_type="int8")
            return True
        except Exception as e:
            self._logger(f"Wake word: Whisper tiny int8 init failed — {e}")
            self._whisper_model = None
            return False

    def stop(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        if self._porcupine is not None:
            try:
                self._porcupine.delete()
            except Exception:
                pass
            self._porcupine = None
        self._oww_model = None
        self._whisper_model = None
        self._ready = False
        self._active_backend = "none"

    def feed(self, frame_int16) -> None:
        """Real-time audio callback safe: copies int16 frame, updates pre-roll, pushes queue."""
        if not self._running:
            return
        try:
            if self._is_speaking_fn and self._is_speaking_fn():
                return
            import numpy as np
            arr = np.asarray(frame_int16, dtype=np.int16)
            data = arr[:, 0].copy() if arr.ndim > 1 else arr.copy()
            self._push_pre_roll(data.tobytes())
            self._queue.put_nowait(data)
        except queue.Full:
            pass
        except Exception:
            pass

    def _loop(self) -> None:
        if self._active_backend == "porcupine":
            self._loop_porcupine()
        elif self._active_backend == "openwakeword":
            self._loop_openwakeword()
        elif self._active_backend == "whisper":
            self._loop_whisper_vad()

    def _loop_porcupine(self) -> None:
        import numpy as np
        frame_len = int(self._porcupine.frame_length)
        buf = np.empty(0, dtype=np.int16)
        while self._running:
            try:
                chunk = self._queue.get()
                if chunk is None or not self._running:
                    break
                if self._is_speaking_fn and self._is_speaking_fn():
                    buf = np.empty(0, dtype=np.int16)
                    continue
                buf = np.concatenate((buf, chunk))
                while buf.size >= frame_len and self._running:
                    frame = buf[:frame_len]
                    buf = buf[frame_len:]
                    if self._porcupine.process(frame) >= 0:
                        self._invoke_detect("")
                        buf = np.empty(0, dtype=np.int16)
                        break
            except Exception as e:
                self._logger(f"Wake word (porcupine): {e}")

    def _loop_openwakeword(self) -> None:
        import numpy as np
        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                if self._is_speaking_fn and self._is_speaking_fn():
                    continue
                scores = self._oww_model.predict(np.asarray(frame, dtype=np.int16))
                score = 0.0
                if isinstance(scores, dict):
                    for k, v in scores.items():
                        if "jarvis" in k.lower() or "chinnu" in k.lower():
                            score = max(score, float(v))
                    if score == 0.0 and scores:
                        score = max(float(v) for v in scores.values())
                if score >= self._threshold:
                    self._invoke_detect("")
            except Exception as e:
                self._logger(f"Wake word (openwakeword): {e}")

    def _loop_whisper_vad(self) -> None:
        """
        Adaptive energy VAD + faster-whisper tiny int8 listener.
        Only invokes Whisper when a real speech burst starts and pauses/reaches ~1.7s,
        keeping idle CPU usage near 0%.
        """
        import numpy as np

        noise_floor = 90.0
        speech_active = False
        silence_chunks = 0
        speech_buf: list[np.ndarray] = []
        total_samples = 0
        max_utterance_samples = int(SAMPLE_RATE * 2.2)
        min_utterance_samples = int(SAMPLE_RATE * 0.32)
        pre_speech_ring: collections.deque[np.ndarray] = collections.deque(maxlen=8)

        def _flush_and_check():
            nonlocal speech_buf, total_samples, speech_active, silence_chunks
            if total_samples >= min_utterance_samples and self._whisper_model is not None:
                pcm = np.concatenate(speech_buf).astype(np.float32) / 32768.0
                # Gentle gain boost for quiet laptop microphones so Whisper hears soft speech
                peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
                if 0.015 < peak < 0.35:
                    pcm = np.clip(pcm * min(4.0, 0.45 / peak), -1.0, 1.0)
                try:
                    segs, _ = self._whisper_model.transcribe(
                        pcm,
                        beam_size=1,
                        best_of=1,
                        temperature=0.0,
                        condition_on_previous_text=False,
                        initial_prompt="Chinnu, Hey Chinnu, చిన్ను",
                        vad_filter=False,
                    )
                    text = " ".join(s.text for s in segs).strip()
                    if text:
                        matched, tail = matches_wake_phrase(text)
                        if matched:
                            self._invoke_detect(tail)
                except Exception as e:
                    self._logger(f"Wake word (whisper): {e}")
            speech_buf = []
            total_samples = 0
            speech_active = False
            silence_chunks = 0

        while self._running:
            try:
                frame = self._queue.get()
                if frame is None or not self._running:
                    break
                if self._is_speaking_fn and self._is_speaking_fn():
                    speech_buf.clear()
                    total_samples = 0
                    speech_active = False
                    continue

                f32 = frame.astype(np.float32)
                rms = float(np.sqrt(np.mean(f32 * f32))) if f32.size else 0.0
                thresh = max(150.0, noise_floor * (2.8 - self._threshold))

                if not speech_active:
                    # Slowly adapt room ambient noise floor when quiet
                    if rms < thresh * 0.85:
                        noise_floor = 0.96 * noise_floor + 0.04 * max(40.0, rms)
                    pre_speech_ring.append(frame)
                    if rms >= thresh:
                        speech_active = True
                        silence_chunks = 0
                        speech_buf = list(pre_speech_ring)
                        total_samples = sum(c.size for c in speech_buf)
                else:
                    speech_buf.append(frame)
                    total_samples += frame.size
                    if rms < thresh * 0.72:
                        silence_chunks += 1
                    else:
                        silence_chunks = 0

                    # End of short wake utterance (~256 ms pause) or max window (~2.2 s)
                    if silence_chunks >= 4 or total_samples >= max_utterance_samples:
                        _flush_and_check()
            except Exception as e:
                self._logger(f"Wake word (VAD loop): {e}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except Exception:
            pass
