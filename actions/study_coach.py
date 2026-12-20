"""
actions/study_coach.py — Tracks mock interview / quiz sessions, topic mastery,
and study streaks for Python, Java, DSA, System Design, or any subject.
"""
from __future__ import annotations

import json
import sys
import threading
from datetime import datetime
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


STATS_FILE = _base_dir() / "memory" / "study_stats.json"
_lock = threading.Lock()


def _load() -> dict:
    if not STATS_FILE.exists():
        return {"topics": {}, "active_session": None}
    try:
        data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("topics", {})
            data.setdefault("active_session", None)
            return data
    except Exception:
        pass
    return {"topics": {}, "active_session": None}


def _save(data: dict) -> None:
    STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def study_coach_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "stats").strip().lower()
    topic = (params.get("topic") or "General").strip()

    with _lock:
        data = _load()

        if action == "start_session":
            data["active_session"] = {
                "topic": topic,
                "correct": 0,
                "total": 0,
                "started": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            _save(data)
            msg = f"Started {topic} practice/interview session. Ask the first question!"
            if player:
                player.write_log(f"SYS: Study Coach started ({topic})")
            return msg

        if action == "record_answer":
            is_correct = bool(params.get("correct", False))
            sess = data.get("active_session") or {
                "topic": topic, "correct": 0, "total": 0,
                "started": datetime.now().strftime("%Y-%m-%d %H:%M"),
            }
            sess_topic = sess.get("topic") or topic
            sess["total"] += 1
            if is_correct:
                sess["correct"] += 1
            data["active_session"] = sess

            t_entry = data["topics"].setdefault(sess_topic, {"correct": 0, "total": 0})
            t_entry["total"] += 1
            if is_correct:
                t_entry["correct"] += 1
            _save(data)

            acc = (sess["correct"] / sess["total"]) * 100.0
            return f"Recorded ({'Correct' if is_correct else 'Needs review'}). Session score: {sess['correct']}/{sess['total']} ({acc:.0f}%)."

        if action == "end_session":
            sess = data.get("active_session")
            if not sess:
                return "No active study session right now."
            total = max(1, sess.get("total", 0))
            correct = sess.get("correct", 0)
            acc = (correct / total) * 100.0 if sess.get("total") else 0.0
            data["active_session"] = None
            _save(data)
            res = f"Completed {sess['topic']} session: {correct}/{sess['total']} ({acc:.0f}% accuracy)."
            if player:
                player.show_content("STUDY COACH SUMMARY", res)
            return res

        # default: stats
        topics = data.get("topics", {})
        if not topics:
            return "No study/interview stats recorded yet. Say 'Start a Python interview session' to begin!"
        lines = []
        for t, s in topics.items():
            tot = max(1, s.get("total", 0))
            acc = (s.get("correct", 0) / tot) * 100.0
            lines.append(f"• {t}: {s.get('correct', 0)}/{s.get('total', 0)} ({acc:.0f}%)")
        res = "Your Study & Interview Mastery:\n" + "\n".join(lines)
        if player:
            player.show_content("STUDY COACH STATS", res)
        return res


TOOL = {
    "name": "study_coach",
    "description": (
        "Interactive Study, Quiz & Mock Interview Coach: starts topic practice "
        "sessions, records answer scores, and shows topic accuracy stats."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: start_session, record_answer, end_session, stats"
            },
            "topic": {
                "type": "STRING",
                "description": "Topic name (e.g., Python, DSA, Java, System Design, English)"
            },
            "correct": {
                "type": "BOOLEAN",
                "description": "Whether the user's answer was correct (for record_answer)"
            }
        },
        "required": ["action"]
    },
    "handler": study_coach_action,
}
