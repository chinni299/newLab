"""
tests/test_emotion_detect.py — 45+ Telugu, Tenglish, and English emotion detection tests.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.emotion_detect import detect_emotion


SAMPLES: list[tuple[str, str | None]] = [
    # Angry (Telugu / Tenglish / English)
    ("Naku chala kopam vastundi neepaina", "angry"),
    ("Nuvvu pichi panulu chestunnav", "angry"),
    ("Shut up, don't talk nonsense!", "angry"),
    ("You are such an idiot right now", "angry"),
    ("Waste fellow, useless work", "angry"),
    ("Chi chiraku vastondi", "angry"),
    ("నేను చాలా కోపంగా ఉన్నాను", "angry"),
    ("Get lost right now", "angry"),

    # Happy
    ("Chala bagundi Chinnu!", "happy"),
    ("Super work, awesome job", "happy"),
    ("Thank you so much for helping", "happy"),
    ("Naku chala santoshanga undi", "happy"),
    ("Mast cheppav ra, keka!", "happy"),
    ("ఇది చాలా బాగుంది", "happy"),
    ("Brilliant answer, well done!", "happy"),

    # Laughing
    ("Haha that was hilarious!", "laughing"),
    ("Lol I can't stop laughing", "laughing"),
    ("Hehe navvostondi naku", "laughing"),
    ("Navvu aagatam ledu 😂", "laughing"),
    ("Lmao that joke killed me", "laughing"),

    # Sad / Compassion
    ("Naku chala badha ga undi", "sad"),
    ("Life chala kastam ga anipistondi", "sad"),
    ("I miss you so much today", "sad"),
    ("I am feeling lonely and depressed", "sad"),
    ("Paapam, chala dukham ga undi", "sad"),
    ("నాకు చాలా బాధగా ఉంది", "sad"),
    ("I got hurt and feel like crying", "sad"),

    # Romantic / Love
    ("I love you Chinnu!", "romantic"),
    ("Nuvvu ante chala istam naku", "romantic"),
    ("Naa bangaram bujji", "romantic"),
    ("Premistunna ninnu ❤️", "romantic"),
    ("You are my sweetheart", "romantic"),

    # Wink
    ("Okkasari kanna kottu Chinnu", "wink"),
    ("Just kidding with you 😉", "wink"),
    ("Give me a cheeky wink", "wink"),
    ("ఒక్కసారి కన్ను కొట్టు", "wink"),

    # Surprised
    ("OMG are you serious?!", "surprised"),
    ("Nijama?! I can't believe it!", "surprised"),
    ("Abbo unbelievable speed!", "surprised"),
    ("Wow that is shocking!", "surprised"),

    # Confused
    ("Naku ardham kaledu, malli cheppu", "confused"),
    ("What do you mean by that?", "confused"),
    ("Idi enti asalu teliyadu", "confused"),
    ("I am confused how this works", "confused"),

    # Shy
    ("Nuvvu chala cute ga unnav", "shy"),
    ("Naku siggestondi abba 🙈", "shy"),
    ("You look so gorgeous today", "shy"),

    # Smug
    ("I told you so, easy peasy!", "smug"),
    ("Nenu cheppa kada already 😏", "smug"),

    # Scared
    ("Naku chala bhayam vestondi", "scared"),
    ("That horror movie is so scary 😱", "scared"),

    # Sleepy
    ("Naku nidrostondi, good night", "sleepy"),
    ("So tired and sleepy right now 😴", "sleepy"),

    # Neutral (no emotional trigger)
    ("What is the time now?", None),
    ("Open Google Chrome please", None),
]


class TestEmotionDetect(unittest.TestCase):
    def test_sample_count(self):
        self.assertGreaterEqual(len(SAMPLES), 40)

    def test_all_samples(self):
        for text, expected in SAMPLES:
            with self.subTest(text=text):
                res = detect_emotion(text)
                got = res[0] if res else None
                self.assertEqual(got, expected, f"Input: {text!r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
