"""
tools/selfcheck.py — Startup & tool-discovery diagnostic for C.H.I.N.N.U OS.

Imports core.action_loader and core.plugin_loader the same way main.py does,
prints discovered/rejected actions and plugins with full exception text,
and checks path/config resolution.
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    print(f"cwd       : {os.getcwd()}")
    print(f"root      : {ROOT}")
    print(f"actions   : {ROOT / 'actions'} (exists={(ROOT / 'actions').is_dir()})")
    print(f"plugins   : {ROOT / 'plugins'} (exists={(ROOT / 'plugins').is_dir()})")
    print(f"config    : {ROOT / 'config'} (exists={(ROOT / 'config').is_dir()})")

    import main as app_main
    from core.action_loader import discover_actions
    from core.plugin_loader import discover_plugins

    inline_names = {t["name"] for t in app_main.TOOL_DECLARATIONS}
    print(f"\nInline tools ({len(inline_names)}): {sorted(inline_names)}")

    action_logs: list[str] = []
    action_reg = discover_actions(
        actions_dir=ROOT / "actions",
        reserved_names=inline_names,
        logger=action_logs.append,
    )
    action_decls = action_reg.get_tool_declarations()
    print(f"\nDiscovered actions ({len(action_decls)}):")
    for rec in getattr(action_reg, "_all_records", []):
        status = "OK" if rec.valid else f"REJECTED: {rec.error}"
        print(f"  - {rec.name} ({rec.file}): {status}")

    # Re-probe any actions/*.py that failed to load or had no TOOL dict
    print("\nDetailed scan of all actions/*.py:")
    for path in sorted((ROOT / "actions").glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod_name = f"actions.{path.stem}"
        try:
            mod = sys.modules.get(mod_name)
            if mod is None:
                import importlib.util
                spec = importlib.util.spec_from_file_location(mod_name, path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            has_tool = hasattr(mod, "TOOL")
            if not has_tool:
                print(f"  [helper/no TOOL] {path.name}")
        except Exception:
            print(f"  [IMPORT ERROR] {path.name}:")
            traceback.print_exc()

    core_names = inline_names | action_reg.names()
    plugin_logs: list[str] = []
    plugin_reg = discover_plugins(
        plugins_dir=ROOT / "plugins",
        core_tool_names=core_names,
        logger=plugin_logs.append,
    )
    plugin_decls = plugin_reg.get_tool_declarations()
    print(f"\nDiscovered plugins ({len(plugin_decls)} enabled / {len(getattr(plugin_reg, '_all_records', []))} total):")
    for rec in getattr(plugin_reg, "_all_records", []):
        status = "OK" if rec.valid else f"REJECTED: {rec.error}"
        print(f"  - {rec.name} ({rec.file}): {status}")

    total = len(inline_names) + len(action_decls) + len(plugin_decls)
    print(f"\nTOTAL DECLARED TOOLS = {total} "
          f"({len(inline_names)} inline + {len(action_decls)} actions + {len(plugin_decls)} plugins)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
