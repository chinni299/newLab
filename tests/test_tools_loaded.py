"""
tests/test_tools_loaded.py — Verify tool discovery (>= 20 tools), get_time clock accuracy,
Ollama time injection, weather default city fallback, and Windows lock_screen.
"""
import ctypes
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestToolsLoadedAndClock(unittest.TestCase):
    def test_at_least_20_tools_loaded(self):
        import main as app_main
        from core.action_loader import discover_actions
        from core.plugin_loader import discover_plugins

        inline_names = {t["name"] for t in app_main.TOOL_DECLARATIONS}
        action_reg = discover_actions(
            actions_dir=ROOT / "actions",
            reserved_names=inline_names,
            logger=lambda _m: None,
        )
        plugin_reg = discover_plugins(
            plugins_dir=ROOT / "plugins",
            core_tool_names=inline_names | action_reg.names(),
            logger=lambda _m: None,
        )
        total_decls = (
            list(app_main.TOOL_DECLARATIONS)
            + action_reg.get_tool_declarations()
            + plugin_reg.get_tool_declarations()
        )
        names = {d["name"] for d in total_decls}
        self.assertGreaterEqual(len(total_decls), 20)
        for required in ("get_time", "computer_settings", "weather_report", "youtube_video", "open_app"):
            self.assertIn(required, names)

    def test_get_time_returns_system_time(self):
        from actions.clock import get_time_action

        before = datetime.now().astimezone()
        out = get_time_action({})
        after = datetime.now().astimezone()

        self.assertIn(before.strftime("%Y-%m-%d"), out)
        self.assertIn(before.strftime("%A"), out)
        # Minute match (allow minute rollover between before and after)
        valid_hm = {before.strftime("%I:%M %p"), after.strftime("%I:%M %p")}
        self.assertTrue(any(hm in out for hm in valid_hm), f"Expected one of {valid_hm} in {out!r}")

    def test_llm_client_injects_time_context(self):
        from core.llm_client import _inject_time_context

        msgs = _inject_time_context([{"role": "user", "content": "time entha?"}])
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("[CURRENT LOCAL DATE & TIME]", msgs[0]["content"])
        self.assertIn("get_time", msgs[0]["content"])
        self.assertIn(datetime.now().astimezone().strftime("%Y-%m-%d"), msgs[0]["content"])

    def test_weather_defaults_to_configured_city(self):
        from actions import weather_report

        with patch.object(weather_report, "_fetch_live_weather", return_value="Weather in Hyderabad: Clear, 25°C") as mock_fetch:
            res = weather_report.weather_action({})
        mock_fetch.assert_called_once()
        self.assertTrue(mock_fetch.call_args[0][0])
        self.assertIn("Hyderabad", res)

    def test_lock_screen_uses_lockworkstation_on_windows(self):
        from actions import computer_settings

        if sys.platform != "win32":
            self.skipTest("Windows-specific LockWorkStation test")
        fake_user32 = MagicMock()
        fake_user32.LockWorkStation.return_value = 1
        with patch.object(ctypes.windll, "user32", fake_user32):
            computer_settings.lock_screen()
        fake_user32.LockWorkStation.assert_called_once()


if __name__ == "__main__":
    unittest.main()
