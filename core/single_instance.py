"""
core/single_instance.py — Prevents multiple simultaneous ChinnuOS instances on Windows.
"""
from __future__ import annotations

import sys


class SingleInstanceGuard:
    """Acquires a Windows named mutex; `already_running` is True if another instance holds it."""

    def __init__(self, name: str = "Local\\ChinnuOS_SingleInstance_Mutex"):
        self.name = name
        self._handle = None
        self._acquired = False
        self.already_running = False

    def acquire(self) -> bool:
        """Acquire the named mutex. Returns True if this is the only instance, False otherwise."""
        if self._acquired:
            return True
        if sys.platform != "win32":
            self._acquired = True
            self.already_running = False
            return True
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            ERROR_ALREADY_EXISTS = 183
            handle = kernel32.CreateMutexW(None, False, self.name)
            err = ctypes.get_last_error()
            if handle:
                if err == ERROR_ALREADY_EXISTS:
                    kernel32.CloseHandle(handle)
                    self._handle = None
                    self._acquired = False
                    self.already_running = True
                    return False
                self._handle = handle
                self._acquired = True
                self.already_running = False
                return True
        except Exception:
            pass
        self._handle = None
        self._acquired = True
        self.already_running = False
        return True

    def release(self) -> None:
        """Release the named mutex if currently held. Safe to call multiple times."""
        if self._handle and sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(self._handle)
            except Exception:
                pass
        self._handle = None
        self._acquired = False

    def __enter__(self) -> SingleInstanceGuard:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()

    @staticmethod
    def focus_existing_window(title_suffix: str = "— NEURAL OS v1.0") -> bool:
        """Best-effort: restore and bring an existing ChinnuOS HUD window to the front."""
        if sys.platform != "win32":
            return False
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            SW_RESTORE = 9
            SW_SHOW = 5
            found: list[int] = []
            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _enum_cb(hwnd, _lparam):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if buf.value.endswith(title_suffix):
                        found.append(hwnd)
                        return False
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
            if not found:
                return False
            hwnd = found[0]
            user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW)
            user32.SetForegroundWindow(hwnd)
            return True
        except Exception:
            return False
