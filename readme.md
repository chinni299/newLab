# C.H.I.N.N.U OS
### *Cognitive Human-Interactive Neural Network Utility* — Multilingual Real-Time AI Desktop Operating System

**C.H.I.N.N.U OS** is an advanced, real-time voice-first AI desktop companion built on the **Gemini Live API** (`gemini-3.1-flash-live-preview`) with a **PyQt6 Neural HUD**. Designed with a warm, human-like conversational Telugu/English persona, Chinnu hears, sees, remembers, and automates your entire Windows/macOS/Linux computer seamlessly.

---

## Core Highlights

- **Natural Human Voice & Bilingual Fluency:** Warm expressive **`Aoede`** voice with everyday spoken Telugu & English fluency (switchable live between `Aoede`, `Kore`, `Puck`, and `Charon` right from the HUD).
- **Zero-Clutter Neural HUD (`ui.py`):**
  - Living audio-reactive **Neural Wave Orb** with 360° radial spectrum halo & 40-bar mirrored equalizer
  - **Cockpit Circular Arc Gauges** for live CPU, RAM, Network, GPU, and Temperature telemetry
  - **Instant HTML Neural Chat Feed** with color-coded conversation cards
  - **2-Row Interactive Quick-Action Dock** (`WhatsApp`, `YouTube`, `Vision`, `Jathakam`, `Weather`, `PC Doctor`, `Notes`, `Memory`, `Audio`, `Theme`)
  - **Custom `chinnu.ico` Branding** & live accent hue wheel theming
- **25 Self-Describing Autonomous Tools (`actions/`):**
  | Category | Tool | Capabilities |
  |---|---|---|
  | **Messaging & Calls** | `send_message` | WhatsApp Desktop fast contact search (`Ctrl+N`), 1–500× repeat messaging (`count`), Voice/Video calls |
  | **Media & Web** | `youtube_video`, `web_search`, `browser_control` | Play/summarize YouTube videos, multi-mode web search, Playwright browser automation |
  | **Vedic Astrology** | `vedic_astrology` | Nirayana Birth Chart (Rashi, Nakshatra, Pada, Lagna, Mahadasha), Telugu Panchangam, Gochara Rashi Phalalu, Compatibility |
  | **PC Commander** | `pc_doctor`, `open_app`, `computer_settings`, `computer_control` | Battery/Disk/Network diagnostics, top RAM process monitor & safe killer, Desktop screenshots, OS controls |
  | **Productivity** | `doc_generator`, `smart_notes`, `life_tracker`, `reminder` | Multi-page styled PDF report generator, Notes & live Countdown Timers, Expense & Habit streak tracker, OS reminders |
  | **Learning & Memory** | `study_coach`, `clipboard_history`, `voice_routines`, `file_processor`, `file_controller` | Mock Interview & Quiz Coach, 20-item Clipboard History, One-word Voice Modes (`coding`, `movie`, `study`, `focus`), File & PDF analysis |

---

## Project Architecture

```text
C.H.I.N.N.U OS/
├── .env                     # GEMINI_API_KEY (loaded via python-dotenv, gitignored)
├── .env.example             # Environment variable template
├── main.py                  # Async Gemini Live engine, audio I/O, non-blocking tool dispatcher, session resumption
├── ui.py                    # PyQt6 Neural OS HUD, cockpit gauges, chat feed, quick dock, overlays
├── core/
│   ├── prompt.txt           # Natural human Telugu/English companion instructions
│   ├── action_loader.py     # Auto-discovery & schema registration for actions/*.py
│   ├── plugin_loader.py     # Drop-in external plugin engine
│   ├── audio_devices.py     # Verified per-host-API microphone/speaker probing
│   ├── confirm.py           # UI-gated confirmation for irreversible power/network actions
│   ├── undo.py              # Reversal stack for file and OS setting changes
│   └── wake_word.py         # Optional offline wake-word detector
├── actions/                 # 25 modular self-describing skills (each exposes TOOL + handler)
├── memory/                  # Persistent JSON stores (long_term, notes, routines, life_tracker, study_stats, astrology)
├── dashboard/               # Encrypted QR-paired phone remote control server
└── config/
    ├── api_keys.json        # API key & user preferences
    └── chinnu.ico           # Custom C.H.I.N.N.U OS desktop & window icon
```

---

## Quick Start

```powershell
cd "<project-directory>"
cp .env.example .env   # Paste your GEMINI_API_KEY into .env
py -3.14 setup.py      # One-time dependency + Playwright install
py -3.14 main.py       # Launch C.H.I.N.N.U OS
```

### Keyboard Shortcuts
- **`F4`** — Mute / Unmute Microphone
- **`F11`** — Toggle Fullscreen HUD
- **`ESC`** — Interrupt Speech Immediately

---

## CREDITS

Based on Mark-LIII (original license retained).
