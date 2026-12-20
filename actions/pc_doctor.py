"""
actions/pc_doctor.py — System diagnostics, battery, disk, network, process
management, and instant screenshots.
"""
from __future__ import annotations

import os
import socket
import time
from datetime import datetime
from pathlib import Path

import psutil


_PROTECTED_PROCS = {
    "system", "idle", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
    "lsass.exe", "svchost.exe", "winlogon.exe", "dwm.exe", "explorer.exe",
    "audiodg.exe", "fontdrvhost.exe", "memory compression",
}


def _battery_info() -> str:
    bat = psutil.sensors_battery()
    if bat is None:
        return "Battery info is unavailable (this looks like a desktop PC or no battery sensor)."
    pct = round(bat.percent, 1)
    plugged = "Plugged in (Charging)" if bat.power_plugged else "On Battery"
    if not bat.power_plugged and bat.secsleft not in (-1, -2, None) and bat.secsleft > 0:
        mins = bat.secsleft // 60
        hrs, rem = divmod(mins, 60)
        left = f", ~{hrs}h {rem}m remaining" if hrs else f", ~{rem}m remaining"
    else:
        left = ""
    return f"Battery: {pct}% — {plugged}{left}."


def _disk_info() -> str:
    parts = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            free_gb = usage.free / (1024 ** 3)
            total_gb = usage.total / (1024 ** 3)
            parts.append(f"{part.device.rstrip(os.sep)} {free_gb:.1f} GB free / {total_gb:.1f} GB ({usage.percent}% used)")
        except Exception:
            continue
    return "Disk storage:\n" + ("\n".join(f"• {p}" for p in parts) if parts else "No drives readable.")


def _network_info() -> str:
    hostname = socket.gethostname()
    ips = []
    for iface, addrs in psutil.net_if_addrs().items():
        for addr in addrs:
            if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                ips.append(f"{iface}: {addr.address}")
    io = psutil.net_io_counters()
    sent_mb = io.bytes_sent / (1024 ** 2)
    recv_mb = io.bytes_recv / (1024 ** 2)
    ip_str = ", ".join(ips[:4]) if ips else "No active LAN/Wi-Fi IPv4"
    return f"Host: {hostname} | Network: {ip_str} | Data this session: ↓ {recv_mb:.1f} MB / ↑ {sent_mb:.1f} MB."


def _top_processes(limit: int = 6) -> str:
    # Prime cpu_percent cleanly
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            name = p.info["name"] or ""
            if not name or name.lower() in ("system idle process", "idle"):
                continue
            mem_mb = (p.info["memory_info"].rss if p.info["memory_info"] else 0) / (1024 ** 2)
            procs.append((mem_mb, p.info["pid"], name))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(reverse=True)
    top = procs[:max(1, min(limit, 15))]
    lines = [f"• {name} (PID {pid}): {mem:.0f} MB RAM" for mem, pid, name in top]
    cpu = psutil.cpu_percent(interval=0.2)
    vm = psutil.virtual_memory()
    return (
        f"CPU: {cpu:.0f}% | RAM: {vm.percent:.0f}% ({vm.used / (1024**3):.1f}/{vm.total / (1024**3):.1f} GB)\n"
        f"Top memory-using apps:\n" + "\n".join(lines)
    )


_APP_KILL_ALIASES = {
    "vscode": "code.exe",
    "vs code": "code.exe",
    "visual studio code": "code.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "brave": "brave.exe",
    "firefox": "firefox.exe",
    "notepad": "notepad.exe",
    "calculator": "calculatorapp.exe",
    "calc": "calculatorapp.exe",
    "spotify": "spotify.exe",
    "terminal": "windowsterminal.exe",
    "paint": "mspaint.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
}


def _close_youtube_tab() -> str | None:
    """If a visible browser window has YouTube open, focus it and close that tab."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import pyautogui
        user32 = ctypes.windll.user32
        found = None

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lp):
            nonlocal found
            if not user32.IsWindowVisible(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln <= 0:
                return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            if "youtube" in buf.value.lower():
                found = hwnd
                return False
            return True

        user32.EnumWindows(_cb, 0)
        if found:
            user32.ShowWindow(found, 9)
            user32.SetForegroundWindow(found)
            time.sleep(0.25)
            pyautogui.hotkey("ctrl", "w")
            return "Closed the YouTube tab."
    except Exception:
        pass
    return None


def _kill_app(target: str) -> str:
    target_clean = (target or "").strip().lower()
    if not target_clean:
        return "Please tell me the app or process name to close."

    if "youtube" in target_clean:
        yt_res = _close_youtube_tab()
        if yt_res:
            return yt_res

    target_clean = _APP_KILL_ALIASES.get(target_clean, target_clean)
    if target_clean in _PROTECTED_PROCS or target_clean.rstrip(".exe") in {p.rstrip(".exe") for p in _PROTECTED_PROCS}:
        return f"Refusing to terminate protected Windows system process '{target}'."

    my_pid = os.getpid()
    killed = 0
    for p in psutil.process_iter(["pid", "name"]):
        try:
            pname = (p.info["name"] or "").lower()
            if p.info["pid"] == my_pid:
                continue
            if target_clean == pname or target_clean == pname.removesuffix(".exe") or target_clean in pname:
                if pname in _PROTECTED_PROCS:
                    continue
                p.terminate()
                killed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if killed == 0:
        return f"No running app matched '{target}'."
    return f"Closed {killed} process(es) matching '{target}'."


def _take_screenshot() -> str:
    try:
        from PIL import ImageGrab
        desktop = Path.home() / "Desktop"
        desktop.mkdir(parents=True, exist_ok=True)
        fname = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        out = desktop / fname
        img = ImageGrab.grab(all_screens=True)
        img.save(out)
        return f"Screenshot saved to Desktop: {fname}"
    except Exception as e:
        return f"Could not save screenshot: {e}"


def _full_health() -> str:
    cpu = psutil.cpu_percent(interval=0.2)
    vm = psutil.virtual_memory()
    bat = _battery_info()
    disk = _disk_info()
    net = _network_info()
    return f"PC Health Check:\n• CPU: {cpu:.0f}% | RAM: {vm.percent:.0f}%\n• {bat}\n• {net}\n{disk}"


def pc_doctor_action(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    action = (params.get("action") or "health").strip().lower()
    target = (params.get("target") or "").strip()

    if action == "battery":
        res = _battery_info()
    elif action == "disk":
        res = _disk_info()
    elif action in ("network", "wifi", "ip"):
        res = _network_info()
    elif action in ("processes", "top", "ram", "slow"):
        res = _top_processes()
    elif action in ("kill", "close_app", "terminate"):
        res = _kill_app(target)
    elif action == "screenshot":
        res = _take_screenshot()
    else:
        res = _full_health()

    if player:
        try:
            player.write_log(f"SYS: {res.splitlines()[0]}")
            if "\n" in res:
                player.show_content("PC DOCTOR", res)
        except Exception:
            pass
    return res


TOOL = {
    "name": "pc_doctor",
    "description": (
        "Windows PC Doctor & Process Commander: check battery %, disk space, "
        "network/IP, find top RAM-hogging apps, safely close stuck apps, take "
        "instant screenshots to Desktop, or run a full PC health check."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: health, battery, disk, network, processes, kill, screenshot"
            },
            "target": {
                "type": "STRING",
                "description": "App/process name to close when action='kill' (e.g., chrome, notepad)"
            }
        },
        "required": ["action"]
    },
    "handler": pc_doctor_action,
}
