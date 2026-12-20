"""
tests/test_single_instance.py — Unit tests for core.single_instance.SingleInstanceGuard.
"""
import io
import sys
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.single_instance import SingleInstanceGuard


class TestSingleInstanceGuard(unittest.TestCase):
    def _unique_name(self) -> str:
        return f"Local\\ChinnuOS_Test_{uuid.uuid4().hex}"

    def test_acquire_and_release_idempotent(self):
        name = self._unique_name()
        g1 = SingleInstanceGuard(name)
        g2 = SingleInstanceGuard(name)
        try:
            self.assertTrue(g1.acquire())
            self.assertFalse(g1.already_running)
            # Calling acquire() twice on the owning guard must remain True
            self.assertTrue(g1.acquire())

            if sys.platform == "win32":
                self.assertFalse(g2.acquire())
                self.assertTrue(g2.already_running)
                # Calling acquire() twice on the blocked guard must stay False
                self.assertFalse(g2.acquire())

            g1.release()
            # Calling release() twice must be safe
            g1.release()

            self.assertTrue(g2.acquire())
            self.assertFalse(g2.already_running)
        finally:
            g1.release()
            g2.release()

    def test_context_manager(self):
        name = self._unique_name()
        g2 = SingleInstanceGuard(name)
        try:
            with SingleInstanceGuard(name) as g1:
                self.assertFalse(g1.already_running)
                self.assertTrue(g1.acquire())
                if sys.platform == "win32":
                    self.assertFalse(g2.acquire())
            # Released automatically on __exit__
            self.assertTrue(g2.acquire())
        finally:
            g2.release()

    def test_main_exits_cleanly_when_already_running(self):
        import main as app_main

        buf = io.StringIO()
        with (
            patch.object(SingleInstanceGuard, "acquire", return_value=False),
            patch.object(SingleInstanceGuard, "focus_existing_window", return_value=False) as mock_focus,
            patch.object(app_main, "JarvisUI") as mock_ui,
            redirect_stdout(buf),
        ):
            app_main.main()

        mock_focus.assert_called_once()
        mock_ui.assert_not_called()
        self.assertIn("already running", buf.getvalue().lower())


if __name__ == "__main__":
    unittest.main()
