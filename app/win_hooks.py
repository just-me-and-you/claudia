"""
Win32 Low-Level Keyboard Hook, Clipboard Sequence Monitor & Persistent UIA Bridge
for Official Windows Claude Desktop (64-bit safe ctypes definitions).
"""

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import threading
import time

# 64-bit safe pointer-sized types
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_QUIT = 0x0012
LLKHF_INJECTED = 0x00000010

VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_C = 0x43
VK_T = 0x54

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK

user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT

user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL

user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL

user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD

user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND

user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def get_foreground_process_name():
    """Fast (<0.1ms) foreground process executable name lookup."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        size = wintypes.DWORD(260)
        buf = ctypes.create_unicode_buffer(260)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def is_claude_foreground():
    return get_foreground_process_name() == "claude.exe"


def _is_key_down(vk):
    return (user32.GetAsyncKeyState(vk) & 0x8000) != 0


def get_clipboard_seq():
    return int(user32.GetClipboardSequenceNumber())


def get_clipboard_text():
    CF_UNICODETEXT = 13
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    for _ in range(4):
        if user32.OpenClipboard(None):
            try:
                if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                    return ""
                h = user32.GetClipboardData(CF_UNICODETEXT)
                if not h:
                    return ""
                ptr = kernel32.GlobalLock(h)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(h)
            finally:
                user32.CloseClipboard()
        time.sleep(0.02)
    return ""


def enable_high_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Persistent PowerShell/.NET UIA Worker Bridge
# ---------------------------------------------------------------------------

class UiaBridge:
    def __init__(self, script_path=None):
        self.script_path = script_path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "uia-worker.ps1")
        self._proc = None
        self._lock = threading.Lock()
        self._seq = 1
        self._closed = False

    def start(self):
        with self._lock:
            self._ensure_proc_locked()

    def _ensure_proc_locked(self):
        if self._closed:
            raise RuntimeError("UiaBridge is closed")
        if self._proc is not None and self._proc.poll() is None:
            return
        creationflags = 0x08000000  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                self.script_path,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        # Wait for {"ready":true}
        ready_line = self._proc.stdout.readline()
        if not ready_line or "ready" not in ready_line:
            raise RuntimeError("UIA 桥接进程未能正常启动")

    def call(self, cmd, **kwargs):
        with self._lock:
            self._ensure_proc_locked()
            req_id = self._seq
            self._seq += 1
            payload = {"id": req_id, "cmd": cmd}
            payload.update(kwargs)
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
                if not line:
                    raise RuntimeError("UIA 进程通道已断开")
                resp = json.loads(line)
                if not resp.get("ok"):
                    raise RuntimeError(resp.get("error") or f"UIA {cmd} failed")
                return resp.get("data")
            except Exception:
                # Reset broken process so next call cleanly restarts it
                self._kill_locked()
                raise

    def _kill_locked(self):
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None

    def close(self):
        with self._lock:
            self._closed = True
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.stdin.write(json.dumps({"id": 0, "cmd": "quit"}) + "\n")
                    self._proc.stdin.flush()
                except Exception:
                    pass
            self._kill_locked()


# ---------------------------------------------------------------------------
# Low-Level Keyboard Hook (Zero-lag, Claude-scoped Enter + Global Hotkeys)
# ---------------------------------------------------------------------------

class ClaudeKeyboardHook:
    def __init__(self, should_intercept_enter, callbacks):
        """
        should_intercept_enter: fast callable () -> bool (no blocking I/O!)
        callbacks: dict with optional keys:
          on_enter, on_alt_enter, on_preview, on_toggle_enabled, on_translate_clipboard
        """
        self.should_intercept_enter = should_intercept_enter
        self.callbacks = callbacks or {}
        self._hook = None
        self._thread = None
        self._thread_id = None
        self._proc_ref = None
        self._running = False

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="CBTKeyHook", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread_id:
            try:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass

    def _dispatch_async(self, key):
        cb = self.callbacks.get(key)
        if cb:
            threading.Thread(target=cb, daemon=True).start()

    def _hook_proc(self, nCode, wParam, lParam):
        try:
            if nCode >= 0 and (wParam == WM_KEYDOWN or wParam == WM_SYSKEYDOWN):
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                # Never intercept synthetic injected keys (prevents infinite loops!)
                if kb.flags & LLKHF_INJECTED:
                    return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

                vk = kb.vkCode
                alt = _is_key_down(VK_MENU)
                ctrl = _is_key_down(VK_CONTROL)
                shift = _is_key_down(VK_SHIFT)
                win = _is_key_down(VK_LWIN) or _is_key_down(VK_RWIN)

                # Global hotkeys: Alt+Shift+T (toggle), Alt+Shift+C (clipboard translate)
                if alt and shift and not ctrl and not win:
                    if vk == VK_T:
                        self._dispatch_async("on_toggle_enabled")
                        return 1
                    if vk == VK_C:
                        self._dispatch_async("on_translate_clipboard")
                        return 1

                # Claude-only hotkeys
                if is_claude_foreground():
                    if vk == VK_RETURN and alt and not ctrl and not shift and not win:
                        self._dispatch_async("on_alt_enter")
                        return 1
                    if vk == VK_T and alt and not ctrl and not shift and not win:
                        self._dispatch_async("on_preview")
                        return 1
                    if vk == VK_RETURN and not alt and not ctrl and not shift and not win:
                        if self.should_intercept_enter():
                            self._dispatch_async("on_enter")
                            return 1
        except Exception:
            pass
        return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

    def _run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        self._proc_ref = HOOKPROC(self._hook_proc)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc_ref, None, 0)
        if not self._hook:
            return
        msg = wintypes.MSG()
        while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if self._hook:
            user32.UnhookWindowsHookEx(self._hook)
            self._hook = None
