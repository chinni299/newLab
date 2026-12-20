import os as _os
_os.environ["PYTHONWARNINGS"] = "ignore::DeprecationWarning"
import warnings
warnings.simplefilter("ignore", DeprecationWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", message=".*shape.*NumPy.*")
warnings.filterwarnings("ignore", message=".*pin_memory.*")

_orig_showwarning = warnings.showwarning
def _quiet_showwarning(message, category, filename, lineno, file=None, line=None):
    msg_s = str(message)
    fn_s  = str(filename or "")
    if category is DeprecationWarning and ("sounddevice" in fn_s or "Setting the shape on a NumPy array" in msg_s):
        return
    if "pin_memory" in msg_s:
        return
    return _orig_showwarning(message, category, filename, lineno, file=file, line=line)
warnings.showwarning = _quiet_showwarning
import platform as _platform
import subprocess as _subprocess

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen

# ─────────────────────────────────────────────────────────────────────────────

# ── Console encoding ─────────────────────────────────────────────────────────
# Status lines in this app carry emoji and arrows ("📤 file_controller → Moved:
# a.txt → Documents/"). On a non-UTF-8 console — cp1254 on a Turkish Windows,
# cp1251 on a Russian one, cp932 on a Japanese one — printing one of those
# raises UnicodeEncodeError, and because the print sits after the tool's own
# try/except, the exception escapes into the receive loop and takes the session
# down. The assistant dies on a log line.
#
# Reconfiguring costs nothing and makes the app start the same way in every
# locale. `errors="replace"` is the belt and braces — a console that genuinely
# cannot render a glyph shows a box instead of killing the process.
import sys as _sys
for _stream in (_sys.stdout, _sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import asyncio
from collections import deque
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import sounddevice as sd
import numpy as np
warnings.simplefilter("ignore", DeprecationWarning)
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_jarvis,
# system_status).
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_voice, get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
)
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core.action_loader        import discover_actions
from core.settings_manager     import load_settings, update_settings, get_effective_user_name
from core.single_instance      import SingleInstanceGuard
from core                      import greeter as chinnu_greeter
from core.proactive            import (
    ProactiveScheduler, ProactiveMessage,
    acknowledge_active_reminders, append_audit_log,
    forget_all_mood_memory, record_mood_observation,
)
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
    matches_wake_phrase, is_sleep_command, play_wake_chime,
)

# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 20.0   # seconds


def _write_chinnu_log(line: str) -> None:
    try:
        with open(BASE_DIR / "log.txt", "a", encoding="utf-8") as _lf:
            _lf.write(f"[{datetime.now().isoformat(timespec='seconds')}] {line}\n")
    except Exception:
        pass

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "models/gemini-3.1-flash-live-preview"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


def _boost_quiet_pcm(samples) -> bytes:
    """Return int16 PCM bytes, gently boosting quiet voice chunks without
    amplifying room silence or clipping loud speech."""
    arr = np.asarray(samples, dtype=np.int16)
    if arr.size == 0:
        return b""
    f = arr.astype(np.float32)
    rms = float(np.sqrt(np.mean(f * f)))
    if rms < 140.0:
        return arr.tobytes()
    peak = float(np.max(np.abs(f)))
    if 0.0 < peak < 4500.0:
        gain = min(2.2, 5000.0 / peak)
        boosted = np.clip(f * gain, -32768.0, 32767.0).astype(np.int16)
        return boosted.tobytes()
    return arr.tobytes()


def _get_api_key() -> str:
    from memory.config_manager import get_gemini_key
    key = get_gemini_key()
    if not key:
        raise KeyError("GEMINI_API_KEY missing in .env and config/api_keys.json")
    return key


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are Chinnu, a warm and intelligent personal AI companion. "
            "Be natural, conversational, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
    # core.action_loader (see JarvisLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop Chinnu. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


class _SleepSignal(Exception):
    """Raised inside the active Gemini TaskGroup when returning to local idle sleep."""


def _is_sleep_signal(exc: BaseException) -> bool:
    if isinstance(exc, _SleepSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_sleep_signal(sub) for sub in exc.exceptions)
    return False


class JarvisLive:
    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self._asst_name     = "Chinnu"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle
        self._wake_event: asyncio.Event | None = None
        self._sleep_event: asyncio.Event | None = None
        self._pending_wake_preroll: bytes = b""
        self._pending_wake_tail: str = ""

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Deliberately in RAM only, never written to disk. Persisting it would
        # make a fresh launch continue yesterday's conversation, which sounds
        # appealing but breaks the session-summary flow: _save_session_summary
        # runs at shutdown and the morning briefing pops it the next day. A
        # conversation that never ends never produces a summary, and the
        # "yesterday we talked about…" line silently disappears.
        self._resume_handle: str | None = None
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._proactive_sched  = ProactiveScheduler(deliver_fn=self._deliver_proactive_message)
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._last_spoke_end   = 0.0               # post-speech speaker-echo guard
        self._emotion_called_this_turn = False
        self._tool_fail_streak = 0
        self._session_log: list[str] = []          # conversation turns for end-of-session summary

        self._enhanced_live = False  # use stable v1beta and always respond to every user utterance
        self._settings      = load_settings()
        self._startup_mode  = "--startup" in sys.argv
        self._greeting_ts   = 0.0
        self._greet_done    = False
        self._commands_since_boot = 0
        self._companion_shrunk_boot = False
        self._last_wall_tick = time.time()
        self._shutting_down = False
        self._online_event  = threading.Event()
        self._is_online     = False

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            logger=lambda msg: (print(f"[Plugins] {msg}"), self.ui.write_log(f"SYS: {msg}")),
        )
        self._connect_audio_buf: deque[bytes] = deque(maxlen=160)
        self._connect_audio_lock = threading.Lock()
        self._report_loaded_tools(_inline_names)
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        self.ui.on_settings_saved = self._on_settings_saved
        self.ui.on_forget_mood    = self._on_forget_mood
        self.ui.on_exit_app       = self._on_exit_app

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        _ww_cfg = self._settings.get("wake_word", {})
        self._wake_enabled     = bool(_ww_cfg.get("enabled", True))
        self._awake            = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = float(_ww_cfg.get("silence_sleep_seconds", WAKE_SLEEP_TIMEOUT))
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)

    # ── Startup tool self-check ──────────────────────────────────────────────

    def _report_loaded_tools(self, inline_names: set[str]) -> None:
        """Log all loaded tools to Neural Feed and log.txt; alert visibly + audibly if 0."""
        for rec in getattr(self._action_registry, "_all_records", []):
            if not rec.valid:
                msg = f"Action rejected: {rec.file} — {rec.error}"
                self.ui.write_log(f"ERR: {msg}")
                _write_chinnu_log(msg)
        for rec in getattr(self._plugin_registry, "_all_records", []):
            if not rec.valid:
                msg = f"Plugin rejected: {rec.file} — {rec.error}"
                self.ui.write_log(f"ERR: {msg}")
                _write_chinnu_log(msg)

        loaded = (
            sorted(inline_names)
            + sorted(self._action_registry.names())
            + [d["name"] for d in self._plugin_registry.get_tool_declarations()]
        )
        if not loaded:
            warn = "ERR: 0 tools loaded! Check actions/ and plugins/."
            print(f"[Tools] {warn}")
            self.ui.write_log(warn)
            _write_chinnu_log(warn)
            threading.Thread(
                target=chinnu_greeter.speak_offline_sapi,
                args=("tools load avvaledu",),
                daemon=True,
            ).start()
            return

        summary = f"{len(loaded)} tools loaded: {', '.join(loaded)}"
        print(f"[Tools] {summary}")
        self.ui.write_log(f"SYS: {summary}")
        _write_chinnu_log(summary)

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (model loads on first start). Idempotent."""
        ww_cfg = self._settings.get("wake_word", {})
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                threshold=float(ww_cfg.get("sensitivity", 0.55)),
                backend=str(ww_cfg.get("engine", "auto")),
                pre_roll_seconds=float(ww_cfg.get("pre_roll_seconds", 3.0)),
                is_speaking_fn=lambda: (
                    self._is_speaking
                    or (time.monotonic() - self._last_spoke_end) < 0.8
                    or bool(self.ui.muted)
                ),
                logger=lambda m: (print(f"[Wake] {m}"), self.ui.write_log(f"SYS: {m}"), _write_chinnu_log(m)),
            )
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self, trailing_text: str = "") -> None:
        """Called from the local wake-detector thread when 'Chinnu' is heard."""
        if self._wake_detector is not None:
            self._pending_wake_preroll = self._wake_detector.get_pre_roll()
            self._wake_detector.clear_pre_roll()
        self._pending_wake_tail = (trailing_text or "").strip()
        self.wake(reason="wake word")

    def wake(self, reason: str = "wake word") -> None:
        if self._awake:
            return
        self._awake = True
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if not self._pending_wake_tail:
            play_wake_chime()
        self.ui.expand_from_companion()
        self.ui.wake_face()
        self.ui.set_emotion("listening", 0.8, 2.5)
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        self.ui.write_log(f"SYS: Awake — {reason}.")
        _write_chinnu_log(f"Awake ({reason}).")
        if self._loop and self._wake_event is not None:
            try:
                self._loop.call_soon_threadsafe(self._wake_event.set)
            except Exception:
                pass

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}. Say '{self._asst_name}' to wake me.")
        _write_chinnu_log(f"Sleeping ({reason}).")
        if self._loop and self._sleep_event is not None:
            try:
                self._loop.call_soon_threadsafe(self._sleep_event.set)
            except Exception:
                pass

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(2)
            if not self._wake_enabled or not self._awake:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason=f"no speech for {int(self._wake_sleep_timeout)}s")

    async def _watch_sleep_exit(self) -> None:
        """Tear down the Gemini Live session as soon as sleep() is triggered."""
        assert self._sleep_event is not None
        await self._sleep_event.wait()
        self._sleep_event.clear()
        raise _SleepSignal()

    async def _idle_local_wait(self) -> None:
        """
        Phase 2 local-only idle loop:
        NO Gemini Live session open, NO audio sent to cloud.
        Streams local mic exclusively into WakeWordDetector until wake() triggers.
        """
        if self._wake_event is not None:
            self._wake_event.clear()
        self._ensure_wake_detector()
        self.ui.set_state("SLEEPING")
        _b = self._wake_detector.backend_name if self._wake_detector else "none"
        self.ui.write_log(f"SYS: Idle (local {_b}) — NO Gemini session open. Say 'Chinnu' to wake.")
        _write_chinnu_log(f"Entered local idle state (backend={_b}).")

        def _idle_cb(indata, frames, time_info, status):
            if self.ui.muted or not self._wake_enabled or self._awake:
                return
            det = self._wake_detector
            if det is not None:
                det.feed(indata)
            try:
                self.ui.set_audio_level(_pcm_level(indata) * 0.45)
            except Exception:
                pass

        mic_stream = None
        try:
            _mic_name = get_input_device()
            if not _mic_name:
                _det = audio_devices.list_devices("input")
                if _det:
                    _mic_name = _det[0]
            _mic_dev = audio_devices.resolve(_mic_name, "input")
            try:
                mic_stream = sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=_mic_dev,
                    callback=_idle_cb,
                )
            except Exception:
                mic_stream = sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=None,
                    callback=_idle_cb,
                )
            mic_stream.start()
        except Exception as e:
            self.ui.write_log(f"SYS: Idle mic warning — {e}")
            mic_stream = None

        try:
            while self._wake_enabled and not self._awake and not self._shutting_down:
                if self._wake_event is not None:
                    try:
                        await asyncio.wait_for(self._wake_event.wait(), timeout=0.5)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(0.5)
        finally:
            if mic_stream is not None:
                try:
                    mic_stream.stop()
                    mic_stream.close()
                except Exception:
                    pass

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            update_settings({"wake_word": {"enabled": True}})
            self._ensure_wake_detector()
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            update_settings({"wake_word": {"enabled": False}})
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        return wake_install(logger=lambda m: self.ui.write_log(f"SYS: {m}"))

    def plugin_say(self, instruction: str) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _is_goodnight_intent(self, text: str) -> bool:
        low = re.sub(r"\s+", " ", (text or "").strip().lower())
        if not low:
            return False
        return any(p in low for p in (
            "good night", "goodnight", "padukuntunna", "padukovali",
            "sleep laptop", "nidra vastundi",
        ))

    def _handle_goodnight_intent(self) -> None:
        def _worker():
            self.ui.set_emotion("sleepy", 1.0, 7.0)
            msg = "Good night అండీ! మంచిగా నిద్ర పోండి. Confirmation తీసుకుని lock చేస్తున్నాను."
            self.ui.write_log(f"{self._asst_name}: {msg}")
            if self.session and self._loop and self._awake:
                try:
                    asyncio.run_coroutine_threadsafe(
                        self.session.send_client_content(
                            turns={"role": "user", "parts": [{
                                "text": "User is going to sleep. Wish them a very warm, caring Telugu+English goodnight in one brief sentence."
                            }]},
                            turn_complete=True,
                        ),
                        self._loop,
                    )
                except Exception:
                    chinnu_greeter.speak_offline_sapi(msg)
            else:
                chinnu_greeter.speak_offline_sapi(msg)
            res = chinnu_greeter.request_goodnight_sleep(self.ui, sleep_mode="lock")
            self.ui.write_log(f"SYS: {res}")
            _write_chinnu_log(f"Goodnight flow -> {res}")
        threading.Thread(target=_worker, daemon=True).start()

    def _deliver_greeting(self, is_resume: bool = False, online: bool | None = None) -> None:
        if not chinnu_greeter.should_greet_now(is_resume=is_resume):
            self._greet_done = True
            return
        if online is None:
            online = chinnu_greeter.check_internet(timeout=2.0)
        text, emo = chinnu_greeter.build_greeting(online=online)
        self.ui.wake_face()
        self.ui.set_emotion(emo, 0.9, 6.0)
        self.ui.write_log(f"{self._asst_name}: {text}")
        _write_chinnu_log(f"Greeting (online={online}, resume={is_resume}): {text}")
        chinnu_greeter.mark_greeted()
        self._greeting_ts = time.monotonic()
        self._greet_done = True

        # If Gemini Live session is open and awake (and user isn't mid-wake-command),
        # let Gemini speak naturally; otherwise speak locally using offline Windows SAPI.
        if (
            self._pending_wake_tail
            or self._pending_wake_preroll
            or self._commands_since_boot > 0
        ):
            return
        if online and self.session and self._awake and self._loop:
            try:
                prompt = (
                    f"Say this greeting warmly in natural Telugu+English voice, then wait quietly for the user: {text}"
                )
                asyncio.run_coroutine_threadsafe(
                    self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": prompt}]},
                        turn_complete=True,
                    ),
                    self._loop,
                )
                return
            except Exception:
                pass
        threading.Thread(
            target=chinnu_greeter.speak_offline_sapi, args=(text,), daemon=True
        ).start()

    def _startup_greeting_worker(self) -> None:
        st_cfg = self._settings.get("startup", {})
        wait_secs = float(st_cfg.get("wait_internet_seconds", 20))
        if self._startup_mode or st_cfg.get("fullscreen_on_startup", True):
            self.ui.show_fullscreen()
        self.ui.wake_face()
        online = chinnu_greeter.wait_for_internet(max_seconds=wait_secs)
        self._is_online = online
        self._online_event.set()
        if not online:
            self.ui.set_state("OFFLINE")
            self.ui.write_log("NET: Offline after 20s wait — using local SAPI voice and retrying in background.")
            _write_chinnu_log("Startup offline after wait; using SAPI.")
        self._deliver_greeting(is_resume=False, online=online)

    async def _run_companion_and_resume_watch(self) -> None:
        while not self._shutting_down:
            await asyncio.sleep(3)
            now_wall = time.time()
            gap = now_wall - self._last_wall_tick
            self._last_wall_tick = now_wall

            min_away = float(self._settings.get("greeting", {}).get("min_away_minutes", 30)) * 60.0
            if gap > min_away and self._greet_done:
                threading.Thread(
                    target=self._deliver_greeting, kwargs={"is_resume": True}, daemon=True
                ).start()
            elif int(now_wall) % 15 < 3:
                await asyncio.to_thread(chinnu_greeter.record_activity)

            # Companion auto-shrink: after greeting + 1st command completes OR after 60s idle
            st_cfg = self._settings.get("startup", {})
            if st_cfg.get("companion_mode_enabled", True) and not self._companion_shrunk_boot and self._greet_done:
                idle_limit = float(st_cfg.get("companion_idle_seconds", 60))
                since_greet = time.monotonic() - self._greeting_ts
                since_speech = time.monotonic() - self._last_user_speech
                with self._speaking_lock:
                    speaking = self._is_speaking
                first_cmd_done = (self._commands_since_boot >= 1 and not speaking and since_speech >= 6.0)
                idle_elapsed = (since_greet >= idle_limit and since_speech >= idle_limit and not speaking)
                if first_cmd_done or idle_elapsed:
                    self._companion_shrunk_boot = True
                    self.ui.enter_companion_mode()
                    self.ui.write_log("SYS: Switched to floating Companion Mode (click face or say Chinnu to expand).")
                    _write_chinnu_log("Entered floating companion mode.")

    def _on_settings_saved(self, new_cfg: dict) -> None:
        self._settings = new_cfg
        ww_cfg = new_cfg.get("wake_word", {})
        self._wake_sleep_timeout = float(ww_cfg.get("silence_sleep_seconds", WAKE_SLEEP_TIMEOUT))
        new_ww_en = bool(ww_cfg.get("enabled", True))
        if new_ww_en != self._wake_enabled:
            self._ui_wake_toggle(new_ww_en)
        self.ui.write_log("SYS: Settings saved and applied.")
        _write_chinnu_log("Settings updated via SettingsOverlay.")

    def _on_forget_mood(self) -> None:
        msg = forget_all_mood_memory()
        self.ui.set_emotion("happy", 0.7, 3.0)
        self.ui.write_log(f"SYS: {msg}")
        _write_chinnu_log(msg)

    def _is_forget_intent(self, text: str) -> bool:
        low = re.sub(r"\s+", " ", (text or "").strip().lower())
        return any(p in low for p in (
            "forget everything", "forget mood", "forget my mood",
            "na mood memory marchipo", "mood marchipo", "delete mood memory",
        ))

    def _deliver_proactive_message(self, msg: ProactiveMessage) -> bool:
        self.ui.wake_face()
        self.ui.set_emotion(msg.emotion or "happy", 0.85, 5.5)
        self.ui.write_log(f"{self._asst_name}: {msg.text}")
        _write_chinnu_log(f"Proactive ({msg.kind}): {msg.text[:140]}")
        if self.session and self._awake and self._loop:
            try:
                prompt = (
                    f"[PROACTIVE REMINDER / CHECK-IN — {msg.kind.upper()}] "
                    f"Say this to the user warmly and naturally in Telugu+English voice: {msg.text}"
                )
                asyncio.run_coroutine_threadsafe(
                    self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": prompt}]},
                        turn_complete=True,
                    ),
                    self._loop,
                )
                return True
            except Exception:
                pass
        threading.Thread(
            target=chinnu_greeter.speak_offline_sapi, args=(msg.text,), daemon=True
        ).start()
        return True

    async def _run_proactive_scheduler(self) -> None:
        """Phase 3 lifetime background scheduler (reminders, briefing, wellbeing, mood, evening)."""
        await asyncio.sleep(5)
        while not self._shutting_down:
            try:
                with self._speaking_lock:
                    speaking = self._is_speaking
                await asyncio.to_thread(
                    self._proactive_sched.tick,
                    self._greet_done,
                    speaking,
                    self._last_user_speech,
                )
            except Exception as e:
                print(f"[ProactiveScheduler] ⚠️ {e}")
            await asyncio.sleep(15)

    def _on_exit_app(self) -> None:
        self._shutting_down = True
        _write_chinnu_log("Application exiting via UI/tray.")
        _os._exit(0)

    def _on_text_command(self, text: str):
        if not self._loop:
            return
        if self._wake_enabled and not self._awake:
            matched, tail = matches_wake_phrase(text)
            if matched:
                self._pending_wake_tail = tail or text
                self.wake(reason="typed wake")
                return
            self.ui.write_log(f"SYS: I'm asleep — say '{self._asst_name}' or tap WAKE NOW first.")
            return
        if not self.session:
            self.ui.write_log("SYS: Connecting live session — please wait a second.")
            return
        self._commands_since_boot += 1
        self._last_user_speech = time.monotonic()
        acknowledge_active_reminders()
        self.ui.wake_face()
        self.ui.trigger_micro_expression("question" if "?" in text else "smile")
        if self._is_forget_intent(text):
            self._on_forget_mood()
            return
        if self._is_goodnight_intent(text):
            self._handle_goodnight_intent()
            return
        record_mood_observation(text)
        if self._wake_enabled and is_sleep_command(text):
            self.sleep(reason="user asked to sleep")
            return
        if not self._emotion_called_this_turn:
            try:
                from core.emotion_detect import apply_fallback_emotion
                apply_fallback_emotion(text, self.ui)
            except Exception:
                pass
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            was_speaking = self._is_speaking
            self._is_speaking = value
        if value:
            self.ui.set_state("SPEAKING")
        else:
            if was_speaking:
                now_m = time.monotonic()
                self._last_spoke_end = now_m
                # Reset silence countdown after Chinnu finishes answering
                self._last_user_speech = max(self._last_user_speech, now_m)
            if not self.ui.muted:
                self.ui.set_state("LISTENING" if self._awake else "SLEEPING")

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[{self._asst_name}] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        self._interrupted = False
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "Chinnu").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "Chinnu"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now().astimezone()
        tz_name  = now.tzname() or "Local"
        utc_off  = now.strftime("%z")
        if len(utc_off) == 5:
            utc_off = f"UTC{utc_off[:3]}:{utc_off[3:]}"
        else:
            utc_off = f"UTC{utc_off}" if utc_off else "UTC"
        time_str = now.strftime("%A, %B %d, %Y — %I:%M:%S %p")
        city     = (self._settings.get("city") or "Hyderabad").strip()
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str} ({now.strftime('%Y-%m-%d %H:%M:%S')}, "
            f"Weekday: {now.strftime('%A')}, Timezone: {tz_name} {utc_off})\n"
            f"Home city: {city}\n"
            f"Never guess the time or date. For any question about time, date, day, "
            f"or how long until something, call get_time.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        _addr = (f"ADDRESS: Always call the user '{_user_name}' warmly."
                 if _user_name
                 else "ADDRESS: Speak warmly and naturally like a close, helpful friend — "
                      "never stiff or overly formal, never say 'sir' unless the user asks.")
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"PERSONALITY & VOICE: Sound 100% like a real, warm, caring human — "
            f"NOT a robot. Speak naturally with everyday conversational flow.\n"
            f"DEFAULT LANGUAGE: Speak in natural, everyday spoken Telugu (తెలుగు) by default. "
            f"When the user speaks Telugu or Tenglish (Telugu-English mix), ALWAYS reply in warm, natural spoken Telugu. "
            f"Only switch to another language if the user explicitly asks you to speak in that language.\n"
            f"{_addr}\n\n"
        )

        parts = [time_ctx, identity_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        all_decls = (
            TOOL_DECLARATIONS
            + self._action_registry.get_tool_declarations()
            + self._plugin_registry.get_tool_declarations()
        )
        print(
            f"[{self._asst_name}] 🛠️ Session tools declared: {len(all_decls)} "
            f"(wake_mode={self._wake_enabled}, awake={self._awake})"
        )
        _write_chinnu_log(
            f"Session tools declared: {len(all_decls)} "
            f"(wake_mode={self._wake_enabled}, awake={self._awake})"
        )

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": all_decls}],
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Proactive audio: JARVIS stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        return types.LiveConnectConfig(**cfg)

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[{self._asst_name}] 🔧 {name}  {args}")
        self.ui.set_state("THINKING")

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            _write_chinnu_log(f"TOOL {name} args={json.dumps(args, ensure_ascii=False)[:200]} -> ok")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "recall_memory":
                # Local file search: no network, no second model. Kept out of
                # the executor deliberately — it is a dictionary scan over a few
                # hundred short strings, and a thread hop would cost more than
                # the work itself.
                result = search_memory(args.get("query", ""), limit=8)

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured. "
                        f"Immediately say ONE short natural sentence in the user's own language, "
                        f"telling them you are looking at their {_stall} right now. "
                        f"Do NOT describe or guess content — the actual image arrives in the NEXT message."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "shutdown_jarvis":
                self.ui.write_log("SYS: Shutdown requested.")
                self.ui.set_emotion("sleepy", 0.9, 3.0)
                result = "Closing Chinnu now."
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye in Telugu."}]},
                                turn_complete=True,
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(1.2)
                    try:
                        self.ui._win.close()
                    except Exception:
                        pass
                    import os as _os
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            elif self._action_registry.has(name):
                if name == "set_emotion":
                    self._emotion_called_this_turn = True
                # file_processor: fall back to the currently-uploaded file when none is given
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                result = r or "Done."
                # System event face cues (non-blocking)
                if name != "set_emotion":
                    res_s = str(result)
                    if "[CONFIRMATION_PENDING]" in res_s:
                        self.ui.set_emotion("neutral", 1.0, 4.0)
                    elif res_s.startswith(("Could not", "Unknown ", "Tool ")):
                        self._tool_fail_streak += 1
                        self.ui.set_emotion("sad" if self._tool_fail_streak >= 2 else "confused", 0.85, 3.2)
                    else:
                        self._tool_fail_streak = 0
                        if not self._emotion_called_this_turn:
                            self.ui.set_emotion("happy", 0.55, 2.2)
                # web_search: mirror results to the on-screen content panel
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = args.get("mode", "search")
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            self._tool_fail_streak += 1
            self.ui.set_emotion("sad" if self._tool_fail_streak >= 2 else "confused", 0.85, 3.5)
            traceback.print_exc()
            self.speak_error(name, e)

        if not self.ui.muted:
            self.ui.set_state("LISTENING")

        append_audit_log("tool", name)
        _args_s = json.dumps(args, ensure_ascii=False, default=str)[:200]
        _res_s  = str(result).replace("\n", " ")[:240]
        _write_chinnu_log(f"TOOL {name} args={_args_s} -> {_res_s}")
        print(f"[{self._asst_name}] 📤 {name} → {str(result)[:80]}")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            # Gemini 3.x Live rejects the old realtime_input.media_chunks field
            # (what `media=...` maps to) and closes the socket with a 1007. Send
            # mic / phone PCM through the new `audio` field instead. Queue items
            # are {"data": <bytes>, "mime_type": <str>} from _listen_audio and
            # the phone relay.
            await self.session.send_realtime_input(
                audio=types.Blob(
                    data=msg["data"],
                    mime_type=msg.get("mime_type", "audio/pcm"),
                )
            )

    async def _listen_audio(self):
        print(f"[{self._asst_name}] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        def callback(indata, frames, time_info, status):
            # ── Wake-word gate ───────────────────────────────────────────────
            # While asleep, the mic audio NEVER goes to Gemini (nothing is
            # streamed, so JARVIS can't respond to speech not addressed to it and
            # nothing leaves the machine). Frames are instead handed to the local
            # detector, which runs its model in ITS OWN thread — the cost here is
            # only a queue push, so the audio path is never slowed. When wake word
            # is off (default) or we're awake, this is a single boolean check.
            if self._wake_enabled and not self._awake:
                det = self._wake_detector
                if det is not None:
                    det.feed(indata)
                return
            with self._speaking_lock:
                jarvis_speaking = self._is_speaking
            echo_tail = (time.monotonic() - self._last_spoke_end) < 0.18
            if not jarvis_speaking and not echo_tail and not self.ui.muted and not self._phone_active:
                data = _boost_quiet_pcm(indata)
                def _enqueue():
                    if self.out_queue.full():
                        try:
                            self.out_queue.get_nowait()
                        except Exception:
                            pass
                    try:
                        self.out_queue.put_nowait({"data": data, "mime_type": "audio/pcm;rate=16000"})
                    except Exception:
                        pass
                loop.call_soon_threadsafe(_enqueue)
                try:
                    self.ui.set_audio_level(_pcm_level(indata))
                except Exception:
                    pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — if unset, prefer the
            # first measured input device from audio_devices so Windows uses the
            # verified host API (DirectSound) rather than falling back to MME.
            _mic_name = get_input_device()
            if not _mic_name:
                _detected = audio_devices.list_devices("input")
                if _detected:
                    _mic_name = _detected[0]
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is not None:
                print(f"[{self._asst_name}] 🎤 Input device: {_mic_name} (idx={_mic_dev})")
            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                print(f"[{self._asst_name}] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                )
                _mic_stream = _open_mic(None)

            with _mic_stream:
                print(f"[{self._asst_name}] 🎤 Mic stream open")
                while True:
                    await asyncio.sleep(0.1)
        except Exception as e:
            print(f"[{self._asst_name}] ❌ Mic: {e}")
            raise

    async def _dispatch_tool_calls(self, function_calls) -> None:
        """Execute tool calls without blocking _receive_audio()."""
        try:
            fn_responses = []
            for fc in function_calls:
                print(f"[{self._asst_name}] 📞 {fc.name}")
                fr = await self._execute_tool(fc)
                fn_responses.append(fr)
            if self.session:
                await self.session.send_tool_response(
                    function_responses=fn_responses
                )
        except Exception as e:
            print(f"[{self._asst_name}] ❌ Tool dispatch: {e}")
            traceback.print_exc()

    async def _receive_audio(self):
        print(f"[{self._asst_name}] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                got_any = False
                async for response in self.session.receive():
                    got_any = True

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None:
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print(f"[{self._asst_name}] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle

                    if getattr(response, "go_away", None) is not None:
                        print(f"[{self._asst_name}] 🔄 Server GoAway received — refreshing session seamlessly")
                        self.ui.write_log("SYS: Refreshing live session…")
                        self.request_reconnect(keep_context=True, reason="session refresh")
                        return

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            if txt and txt != (out_buf[-1] if out_buf else ""):
                                out_buf.append(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                in_buf.append(txt)
                                self._last_user_speech = time.monotonic()
                                self.ui.wake_face()
                                self.ui.trigger_micro_expression("question" if "?" in txt else "smile")

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                in_buf  = []
                                out_buf = []
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self._commands_since_boot += 1
                                acknowledge_active_reminders()
                                record_mood_observation(full_in)
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                if self._is_forget_intent(full_in):
                                    self._on_forget_mood()
                                elif self._is_goodnight_intent(full_in):
                                    self._handle_goodnight_intent()
                                elif self._wake_enabled and is_sleep_command(full_in):
                                    async def _delayed_sleep():
                                        await asyncio.sleep(1.5)
                                        self.sleep(reason="user ended session")
                                    asyncio.create_task(_delayed_sleep())
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            # Fallback emotion classifier when LLM didn't call set_emotion
                            if not self._emotion_called_this_turn:
                                try:
                                    from core.emotion_detect import apply_fallback_emotion
                                    if not apply_fallback_emotion(full_out, self.ui):
                                        apply_fallback_emotion(full_in, self.ui)
                                except Exception:
                                    pass
                            self._emotion_called_this_turn = False

                            # Vision injection: model finished tool-response turn → now send the image
                            if self._pending_vision and self.session:
                                import base64 as _b64
                                img_b, mime_t, question, angle = self._pending_vision
                                self._pending_vision = None
                                b64 = _b64.b64encode(img_b).decode("ascii")
                                print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")
                                await self.session.send_client_content(
                                    turns={"role": "user", "parts": [
                                        {"inline_data": {"mime_type": mime_t, "data": b64}},
                                        {"text": question},
                                    ]},
                                    turn_complete=True,
                                )
                                # Mark next turn_complete behaviour depending on angle
                                if self._vision_cam_active:
                                    # Camera: keep busy until JARVIS finishes speaking the answer
                                    self._vision_cam_active    = False
                                    self._vision_close_pending = True
                                else:
                                    # Screen-only: no camera to close; release busy flag now
                                    self._vision_busy = False
                            elif self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        asyncio.create_task(
                            self._dispatch_tool_calls(response.tool_call.function_calls)
                        )
                if not got_any:
                    raise ConnectionError("Live session stream ended")
        except Exception as e:
            print(f"[{self._asst_name}] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print(f"[{self._asst_name}] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            print(f"[{self._asst_name}] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                raise
            print(f"[{self._asst_name}] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
            self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
            stream = _open_spk(None)

        _silent_ticks = 0   # counts consecutive 0.1 s timeouts with empty queue
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                    _silent_ticks = 0  # audio arrived — reset silence counter
                except asyncio.TimeoutError:
                    # Queue has been empty for another 0.1 s tick.
                    if self.audio_in_queue.empty():
                        _silent_ticks += 1

                    # After 0.3 s of silence, release the speaking lock so the
                    # mic is unblocked — even if turn_done_event never fires
                    # (can happen with wired earphones or an interrupted turn).
                    if _silent_ticks >= 2 and self._is_speaking:
                        self.set_speaking(False)
                        if self._turn_done_event:
                            self._turn_done_event.clear()
                        _silent_ticks = 0

                    # Also honour the normal turn_done path immediately.
                    elif (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                        _silent_ticks = 0
                    continue

                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # Drive the HUD waveform from JARVIS's own voice while speaking.
                try:
                    self.ui.set_audio_level(_pcm_level(
                        np.frombuffer(bytes(batch), dtype=np.int16)))
                except Exception:
                    pass

                try:
                    await asyncio.to_thread(stream.write, bytes(batch))
                except (RuntimeError, asyncio.CancelledError):
                    break   # executor shutting down — exit cleanly
        except Exception as e:
            print(f"[{self._asst_name}] ❌ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 — instant greeting (no tools) → speech starts in <1s
          Phase 2 — news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately — runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # ── Phase 1: instant greeting ─────────────────────────────────────────
        # The briefing fires before the user has said anything, so the
        # remembered language is the only signal there is. It is a starting
        # point, not a setting: the moment they reply, their language wins.
        lang_clause = (f" Speak this greeting in {lang}, then follow the "
                       f"user's own language from their first reply onward."
                       if lang else "")
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available — pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        self._interrupted = False
        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        self.ui.write_log("SYS: Briefing phase 1 (greeting) sent.")

        # ── Phase 2: fire as soon as Phase 1 audio is done ───────────────────
        async def _deliver_news():
            try:
                lang_str = (f" Speak in {lang} unless the user has since "
                            f"spoken another language, in which case use theirs."
                            if lang else "")

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel — whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=4.0)
                except Exception:
                    news_text = ""

                if not self.session:
                    return

                if news_text and len(news_text) > 60:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                self._interrupted = False
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": p2}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                self.ui.write_log(f"SYS: Briefing phase 2 failed: {e}")

        asyncio.create_task(_deliver_news())

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        self._session_log = []    # reset immediately so the next session starts clean

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=_get_api_key())
            cfg = types.GenerateContentConfig(
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True)
            )
            summary = ""
            for _m in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest"):
                try:
                    resp = await asyncio.to_thread(
                        client.models.generate_content,
                        model=_m,
                        contents=prompt,
                        config=cfg,
                    )
                    summary = (resp.text or "").strip()
                    if summary:
                        break
                except Exception:
                    continue
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session or not self._awake:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] ⚠️ Could not send alert: {e}")

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            self.ui.write_log(f"SYS: Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                if self._wake_enabled and not self._awake:
                    self._pending_wake_tail = text
                    self.wake(reason="remote command")
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    if not self._pending_wake_tail:
                        await self.session.send_client_content(
                            turns={"role": "user", "parts": [{"text": text}]},
                            turn_complete=True,
                        )
                    else:
                        self._pending_wake_tail = ""
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._sleep_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        # Phase 1 & 3: startup greeting + resume/companion watcher + proactive scheduler
        threading.Thread(target=self._startup_greeting_worker, daemon=True).start()
        asyncio.create_task(self._run_companion_and_resume_watch())
        asyncio.create_task(self._run_proactive_scheduler())

        while not self._shutting_down:
            if self._wake_enabled and not self._awake:
                await self._idle_local_wait()
                if self._shutting_down:
                    break
                if not self._awake:
                    continue

            _conn_mic = None
            try:
                with self._connect_audio_lock:
                    self._connect_audio_buf.clear()

                def _conn_cb(indata, frames, time_info, status):
                    if self.ui.muted or self._phone_active:
                        return
                    data = _boost_quiet_pcm(indata)
                    if data:
                        with self._connect_audio_lock:
                            self._connect_audio_buf.append(data)

                if self._wake_enabled and not self.ui.muted:
                    try:
                        _m_name = get_input_device()
                        if not _m_name:
                            _det = audio_devices.list_devices("input")
                            if _det:
                                _m_name = _det[0]
                        _m_dev = audio_devices.resolve(_m_name, "input")
                        try:
                            _conn_mic = sd.InputStream(
                                samplerate=SEND_SAMPLE_RATE, channels=CHANNELS,
                                dtype="int16", blocksize=CHUNK_SIZE,
                                device=_m_dev, callback=_conn_cb,
                            )
                        except Exception:
                            _conn_mic = sd.InputStream(
                                samplerate=SEND_SAMPLE_RATE, channels=CHANNELS,
                                dtype="int16", blocksize=CHUNK_SIZE,
                                device=None, callback=_conn_cb,
                            )
                        _conn_mic.start()
                    except Exception:
                        _conn_mic = None

                print(f"[{self._asst_name}] Connecting...")
                self.ui.set_state("THINKING")
                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                # v1alpha carries proactive audio; if it gets rejected we fall
                # back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    if _conn_mic is not None:
                        try:
                            _conn_mic.stop()
                            _conn_mic.close()
                        except Exception:
                            pass
                        _conn_mic = None

                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=320)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    print(f"[{self._asst_name}] Connected.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    self._awake = True
                    self.ui.set_state("LISTENING")
                    self.ui.write_log(f"SYS: {self._asst_name} live session connected.")

                    # Replay pre-roll + audio captured during WebSocket connect so zero words are lost
                    _preroll = self._pending_wake_preroll
                    self._pending_wake_preroll = b""
                    if _preroll:
                        try:
                            _preroll = _boost_quiet_pcm(np.frombuffer(_preroll, dtype=np.int16))
                        except Exception:
                            pass
                    with self._connect_audio_lock:
                        _conn_audio = b"".join(self._connect_audio_buf)
                        self._connect_audio_buf.clear()
                    _combined_wake_audio = _preroll + _conn_audio
                    if _combined_wake_audio:
                        for _off in range(0, len(_combined_wake_audio), 2048):
                            _chunk = _combined_wake_audio[_off : _off + 2048]
                            try:
                                self.out_queue.put_nowait({"data": _chunk, "mime_type": "audio/pcm;rate=16000"})
                            except asyncio.QueueFull:
                                break
                        self._pending_wake_tail = ""
                    elif self._pending_wake_tail:
                        _tail_txt = self._pending_wake_tail
                        self._pending_wake_tail = ""
                        await self.session.send_client_content(
                            turns={"role": "user", "parts": [{"text": _tail_txt}]},
                            turn_complete=True,
                        )

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    if self._sleep_event is not None:
                        self._sleep_event.clear()
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._watch_sleep_exit())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    if not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_sleep_signal(e):
                    print(f"[{self._asst_name}] Returned to local sleep mode.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                if _is_reconnect_signal(e):
                    print(f"[{self._asst_name}] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    print(f"[{self._asst_name}] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                print(f"[{self._asst_name}] Error ({type(e).__name__}): {e}")
                traceback.print_exc()
                try:
                    with open(BASE_DIR / "log.txt", "a", encoding="utf-8") as _lf:
                        _lf.write(f"[{datetime.now().isoformat()}] {type(e).__name__}: {e}\n")
                        _lf.writelines(traceback.format_exception(e))
                except Exception:
                    pass

                # Gemini server rejects an empty-output turn that results from
                # an interrupted response (the model had nothing to say because
                # we discarded its audio mid-flight). This is NOT a crash — the
                # session is still alive. Just clear the interrupted flag, reset
                # the UI to LISTENING and loop back without a reconnect.
                if "model output" in err_str or "output text" in err_str or "tool calls" in err_str:
                    print(f"[{self._asst_name}] Interrupted-turn rejection — recovering in place.")
                    self._interrupted = False
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: Interrupted — listening...")
                    self._conn_backoff = 0
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str or "1007" in err_str:
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print(f"[{self._asst_name}] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.set_state("OFFLINE")
                    self.ui.set_emotion("surprised", 0.65, 2.0)
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s. "
                        "(a VPN may be required)"
                    )
                else:
                    self._conn_backoff = 3
            finally:
                if _conn_mic is not None:
                    try:
                        _conn_mic.stop()
                        _conn_mic.close()
                    except Exception:
                        pass
                    _conn_mic = None
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("THINKING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "reconnecting"})

            delay = 1 if self._resume_handle else getattr(self, "_conn_backoff", 3)
            print(f"[{self._asst_name}] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    _guard = SingleInstanceGuard()
    if not _guard.acquire():
        SingleInstanceGuard.focus_existing_window()
        print("[Chinnu] Another instance of C.H.I.N.N.U OS is already running. Exiting.")
        return

    _startup = "--startup" in sys.argv
    ui = JarvisUI("")
    _st_cfg = load_settings().get("startup", {})
    if _startup or _st_cfg.get("fullscreen_on_startup", True):
        ui.show_fullscreen()
    ui.wake_face()

    def runner():
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")
        finally:
            _guard.release()

    threading.Thread(target=runner, daemon=True).start()
    try:
        ui.root.mainloop()
    finally:
        _guard.release()

if __name__ == "__main__":
    main()