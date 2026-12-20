"""
scripts/install_autostart.py — Installs or removes Windows auto-start for C.H.I.N.N.U OS.

Usage:
  py -3.14 scripts/install_autostart.py --install
  py -3.14 scripts/install_autostart.py --uninstall
  py -3.14 scripts/install_autostart.py --status
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASK_NAME = "ChinnuOS"


def _pythonw_path() -> Path:
    exe = Path(sys.executable)
    pw = exe.parent / "pythonw.exe"
    return pw if pw.exists() else exe


def _startup_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "ChinnuOS.lnk"


def _create_startup_shortcut(target: str, args: str, workdir: str) -> bool:
    lnk = str(_startup_shortcut_path())
    Path(lnk).parent.mkdir(parents=True, exist_ok=True)
    ico = ROOT / "config" / "chinnu.ico"
    icon_loc = str(ico) if ico.exists() else f"{target},0"
    try:
        from win32com.client import Dispatch
        sh = Dispatch("WScript.Shell")
        sc = sh.CreateShortCut(lnk)
        sc.TargetPath = target
        sc.Arguments = args
        sc.WorkingDirectory = workdir
        sc.Description = "C.H.I.N.N.U OS Personal AI Assistant"
        sc.IconLocation = icon_loc
        sc.save()
        return True
    except Exception:
        return False


def install_autostart() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Auto-start installer is for Windows."

    pw = str(_pythonw_path())
    main_py = str(ROOT / "main.py")
    xml_body = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>C.H.I.N.N.U OS — Voice-first Personal AI Assistant</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>PT5S</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{pw}</Command>
      <Arguments>"{main_py}" --startup</Arguments>
      <WorkingDirectory>{str(ROOT)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    import tempfile
    fd, tmp_xml = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(xml_body)
        r = subprocess.run(
            ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", tmp_xml, "/F"],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            return True, f"Scheduled Task '{TASK_NAME}' installed (5s logon delay, restart on failure)."
    except Exception:
        pass
    finally:
        try:
            os.remove(tmp_xml)
        except Exception:
            pass

    # Fallback to Startup folder shortcut
    if _create_startup_shortcut(pw, f'"{main_py}" --startup', str(ROOT)):
        return True, f"Startup shortcut created at {_startup_shortcut_path()}."
    return False, "Could not install Scheduled Task or Startup shortcut."


def uninstall_autostart() -> tuple[bool, str]:
    removed = []
    if sys.platform == "win32":
        r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True)
        if r.returncode == 0:
            removed.append("Scheduled Task")
    lnk = _startup_shortcut_path()
    if lnk.exists():
        try:
            lnk.unlink()
            removed.append("Startup shortcut")
        except Exception:
            pass
    if removed:
        return True, "Removed: " + ", ".join(removed)
    return True, "No ChinnuOS auto-start entries were present."


def status_autostart() -> str:
    if sys.platform != "win32":
        return "Non-Windows OS"
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True, text=True)
    has_task = (r.returncode == 0)
    has_lnk = _startup_shortcut_path().exists()
    return f"ScheduledTask={has_task}, StartupShortcut={has_lnk}"


def main() -> None:
    ap = argparse.ArgumentParser(description="C.H.I.N.N.U OS Windows Auto-Start Installer")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--install", action="store_true")
    g.add_argument("--uninstall", action="store_true")
    g.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.install:
        ok, msg = install_autostart()
        print(msg)
        sys.exit(0 if ok else 1)
    elif args.uninstall:
        ok, msg = uninstall_autostart()
        print(msg)
        sys.exit(0 if ok else 1)
    else:
        print(status_autostart())


if __name__ == "__main__":
    main()
