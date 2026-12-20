"""
actions/life_tracker.py — Personal Expense, Budget & Daily Habit Tracker.
Persists everything locally in memory/life_tracker.json.
"""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


TRACKER_FILE = _base_dir() / "memory" / "life_tracker.json"
_lock = threading.Lock()


def _load() -> dict:
    if not TRACKER_FILE.exists():
        return {"expenses": [], "habits": {}}
    try:
        data = json.loads(TRACKER_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("expenses", [])
            data.setdefault("habits", {})
            return data
    except Exception:
        pass
    return {"expenses": [], "habits": {}}


def _save(data: dict) -> None:
    TRACKER_FILE.parent.mkdir(parents=True, exist_ok=True)
    TRACKER_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def life_tracker_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "summary").strip().lower()

    with _lock:
        data = _load()
        today = datetime.now().strftime("%Y-%m-%d")

        if action == "add_expense":
            try:
                amount = float(params.get("amount") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            if amount <= 0:
                return "Please specify a positive expense amount."
            category = (params.get("category") or "general").strip().title()
            note = (params.get("note") or category).strip()
            data["expenses"].append({
                "amount": round(amount, 2),
                "category": category,
                "note": note,
                "date": today,
                "time": datetime.now().strftime("%H:%M"),
            })
            _save(data)
            msg = f"Logged expense: ₹{amount:.0f} for {note} ({category})."
            if player:
                player.write_log(f"SYS: {msg}")
            return msg

        if action == "summary":
            period = (params.get("period") or "month").strip().lower()
            now_dt = datetime.now()
            if period == "today":
                cutoff = today
            elif period == "week":
                cutoff = (now_dt - timedelta(days=7)).strftime("%Y-%m-%d")
            else:
                cutoff = now_dt.strftime("%Y-%m-01")

            rows = [e for e in data["expenses"] if e.get("date", "") >= cutoff]
            if not rows:
                return f"No expenses recorded for {period}."
            total = sum(float(e["amount"]) for e in rows)
            by_cat: dict[str, float] = {}
            for e in rows:
                c = e.get("category", "General")
                by_cat[c] = by_cat.get(c, 0.0) + float(e["amount"])
            cat_lines = [f"• {c}: ₹{v:.0f}" for c, v in sorted(by_cat.items(), key=lambda x: -x[1])]
            res = f"Expense Summary ({period}): Total ₹{total:.0f} across {len(rows)} entries\n" + "\n".join(cat_lines)
            if player:
                player.show_content("EXPENSE TRACKER", res)
            return res

        if action == "log_habit":
            habit = (params.get("habit") or params.get("note") or "").strip()
            if not habit:
                return "Please specify which habit you completed (e.g., Gym, Reading)."
            key = habit.lower()
            entry = data["habits"].setdefault(key, {"name": habit, "dates": []})
            if today not in entry["dates"]:
                entry["dates"].append(today)
            entry["dates"] = sorted(set(entry["dates"]))
            _save(data)
            # Calculate streak ending today
            streak = 0
            cur = datetime.now().date()
            date_set = set(entry["dates"])
            while cur.strftime("%Y-%m-%d") in date_set:
                streak += 1
                cur -= timedelta(days=1)
            msg = f"Checked off '{entry['name']}' for today! Current streak: {streak} day(s)."
            if player:
                player.write_log(f"SYS: {msg}")
            return msg

        if action == "habits":
            if not data["habits"]:
                return "No habits tracked yet."
            lines = []
            for h in data["habits"].values():
                dates = h.get("dates", [])
                done_today = "✅ today" if today in dates else "⏳ pending"
                lines.append(f"• {h['name']}: {len(dates)} total day(s) ({done_today})")
            res = "Your Daily Habits:\n" + "\n".join(lines)
            if player:
                player.show_content("HABIT TRACKER", res)
            return res

        return "Unknown tracker action. Use: add_expense, summary, log_habit, habits."


TOOL = {
    "name": "life_tracker",
    "description": (
        "Tracks personal daily expenses (by amount, category, note) and daily "
        "habits/streaks locally."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: add_expense, summary, log_habit, habits"
            },
            "amount": {
                "type": "NUMBER",
                "description": "Expense amount in rupees/currency (for add_expense)"
            },
            "category": {
                "type": "STRING",
                "description": "Expense category (Food, Travel, Shopping, Bills, etc.)"
            },
            "note": {
                "type": "STRING",
                "description": "Short expense description (e.g., Lunch, Petrol)"
            },
            "period": {
                "type": "STRING",
                "description": "For summary: today, week, or month"
            },
            "habit": {
                "type": "STRING",
                "description": "Habit name for log_habit (e.g., Gym, Coding, Meditation)"
            }
        },
        "required": ["action"]
    },
    "handler": life_tracker_action,
}
