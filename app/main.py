"""
Claudia — Apple HIG / Liquid Glass Edition (PyQt5 + QWebEngineView)
Native Windows desktop companion for the official Claude Desktop app.
"""

import ctypes
from ctypes import wintypes
import datetime
import hashlib
import json
import os
import sys
import threading
import time

# Ensure local app/ modules resolve cleanly regardless of working directory
APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(APP_DIR)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from paths import UI_DIR, UIA_WORKER_PATH
from icon_rotator import (
    OWL_ICONS,
    get_daily_icon_index,
    get_icon_info,
    set_windows_app_id,
    sync_desktop_shortcut_icon,
)
from translator_service import (
    ENGINE_PRESETS,
    clear_cache,
    contains_chinese,
    has_translatable_english,
    load_config,
    normalize_config,
    parse_markdown_segments,
    save_config,
    translate_batch,
    translate_text,
)
from win_hooks import (
    ClaudeKeyboardHook,
    UiaBridge,
    get_clipboard_seq,
    get_clipboard_text,
    is_claude_foreground,
)

from PyQt5.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QIcon
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEnginePage, QWebEngineView
from PyQt5.QtWidgets import QApplication, QMainWindow


# ---------------------------------------------------------------------------
# Win32 DWM & Physical-Pixel Window Positioning Helpers
# ---------------------------------------------------------------------------

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_uint,
]
user32.SetWindowPos.restype = wintypes.BOOL


def apply_win11_dwm(hwnd, dark_mode=False):
    """Apply Windows 11 native rounded corners + synced dark/light caption tint."""
    if not hwnd:
        return
    try:
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        val_dark = ctypes.c_int(1 if dark_mode else 0)
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 20, ctypes.byref(val_dark), ctypes.sizeof(val_dark))
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33 (DWMWCP_ROUND = 2)
        val_round = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(val_round), ctypes.sizeof(val_round))
        # DWMWA_CAPTION_COLOR = 35 (COLORREF is 0x00BBGGRR)
        # Light: #F2F2F7 -> 0x00F7F2F2, Dark: #141416 -> 0x00161414
        caption_color = ctypes.c_uint32(0x00161414 if dark_mode else 0x00F7F2F2)
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
    except Exception:
        pass


def set_window_topmost(hwnd, topmost):
    if not hwnd:
        return
    try:
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            HWND_TOPMOST if topmost else HWND_NOTOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
    except Exception:
        pass


def move_window_physical(hwnd, x, y, w, h):
    if not hwnd:
        return
    try:
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            None,
            int(x),
            int(y),
            int(w),
            int(h),
            SWP_NOZORDER | SWP_NOACTIVATE,
        )
    except Exception:
        pass


def _hash_text(s):
    return hashlib.sha1(str(s or "").encode("utf-8", errors="ignore")).hexdigest()[:16]


def _file_url(path):
    return QUrl.fromLocalFile(path).toString()


# ---------------------------------------------------------------------------
# QWebChannel Bridge Object
# ---------------------------------------------------------------------------

class ClaudiaBridge(QObject):
    hostEvent = pyqtSignal(str)
    _internalStatus = pyqtSignal(dict)
    _internalAddCard = pyqtSignal(str, dict)
    _internalRerenderPane = pyqtSignal(str)
    _internalToggleEnabled = pyqtSignal()
    _internalTranslateClip = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self.win = window

    def emit_event(self, event_type, data=None):
        payload = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
        self.hostEvent.emit(payload)

    @pyqtSlot()
    def frontendReady(self):
        self.win.on_frontend_ready()

    @pyqtSlot(str)
    def updateConfig(self, raw_json):
        try:
            patch = json.loads(raw_json)
            if isinstance(patch, dict):
                self.win.apply_config_patch(patch)
        except Exception:
            pass

    @pyqtSlot()
    def toggleSidePane(self):
        self.win.toggle_side_pane_manual()

    @pyqtSlot(str, str)
    def sendFromPane(self, pane_id, text):
        self.win.send_from_pane_input(pane_id, text)

    @pyqtSlot(str)
    def manualScan(self, pane_id):
        self.win.manual_scan_reply(pane_id)

    @pyqtSlot(str)
    def clearPane(self, pane_id):
        self.win.clear_pane_cards(pane_id)

    @pyqtSlot(str, int)
    def retranslateCard(self, pane_id, card_idx):
        self.win.retranslate_card(pane_id, card_idx)

    @pyqtSlot(str, str)
    def copyText(self, text, notice):
        self.win.copy_to_clipboard(text, notice)

    @pyqtSlot()
    def translateClipboard(self):
        self.win.translate_clipboard_now()

    @pyqtSlot()
    def launchClaude(self):
        self.win.launch_claude()

    @pyqtSlot()
    def cycleIcon(self):
        self.win.cycle_owl_icon_manual()

    @pyqtSlot(str)
    def testEngine(self, raw_draft_json):
        self.win.test_engine_async(raw_draft_json)


# ---------------------------------------------------------------------------
# Main PyQt5 Window
# ---------------------------------------------------------------------------

class ClaudiaWindow(QMainWindow):
    def __init__(self, start_services=True):
        super().__init__()
        self.cfg = load_config()
        self.setWindowTitle("Claudia")
        self.resize(470, 860)
        self.setMinimumSize(380, 520)

        self.cards = {"main": [], "side": []}
        self.seen_reply_hashes = set()
        self.last_claude_status = {"found": False}
        self.last_claude_active_ts = 0.0
        self.last_clip_seq = get_clipboard_seq()
        self.ignore_clip_until = 0.0
        self.sending_lock = threading.Lock()
        self.is_sending = False
        self._stop_event = threading.Event()
        self._pending_replies = {}
        self._last_dock_tuple = None
        self._startup_seeded = False
        self._side_pane_visible = False
        self._manual_side_override = None
        self._active_pane = "main"
        self._icon_date = datetime.date.today()
        self._icon_idx = get_daily_icon_index(self._icon_date)
        self._start_services_flag = start_services

        self.uia = UiaBridge(UIA_WORKER_PATH)
        self.kb_hook = None

        # Setup WebEngineView + QWebChannel
        self.bridge = ClaudiaBridge(self)
        self.bridge._internalStatus.connect(self._on_claude_status)
        self.bridge._internalAddCard.connect(self._on_add_card)
        self.bridge._internalRerenderPane.connect(self._on_rerender_pane)
        self.bridge._internalToggleEnabled.connect(self._on_toggle_enabled_hotkey)
        self.bridge._internalTranslateClip.connect(self.translate_clipboard_now)

        self.web = QWebEngineView(self)
        self.web.setContextMenuPolicy(Qt.NoContextMenu)
        bg = QColor("#141416" if self.cfg.get("theme") == "dark" else "#F2F2F7")
        self.web.page().setBackgroundColor(bg)

        self.channel = QWebChannel(self.web.page())
        self.channel.registerObject("claudiaBridge", self.bridge)
        self.web.page().setWebChannel(self.channel)
        self.setCentralWidget(self.web)

        ui_index = os.path.join(UI_DIR, "index.html")
        self.web.load(QUrl.fromLocalFile(ui_index))

        self._apply_owl_icon(sync_shortcut=start_services)

        # Timers for clipboard polling & midnight icon rotation
        self.clip_timer = QTimer(self)
        self.clip_timer.setInterval(280)
        self.clip_timer.timeout.connect(self._poll_clipboard)

        self.icon_timer = QTimer(self)
        self.icon_timer.setInterval(60000)
        self.icon_timer.timeout.connect(self._check_daily_icon_rotation)

        if start_services:
            self._start_background_services()
            self.clip_timer.start()
            self.icon_timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        hwnd = int(self.winId())
        apply_win11_dwm(hwnd, dark_mode=(self.cfg.get("theme") == "dark"))
        set_window_topmost(hwnd, bool(self.cfg.get("alwaysOnTop", True)))

    # -----------------------------------------------------------------------
    # Frontend Sync & Configuration
    # -----------------------------------------------------------------------

    def on_frontend_ready(self):
        _, info = get_icon_info(self._icon_idx)
        self.bridge.emit_event(
            "init",
            {
                "config": self.cfg,
                "sideVisible": self._side_pane_visible,
                "activePane": self._active_pane,
                "iconPng": _file_url(info["png64"]),
                "iconLabel": info["label"],
                "cards": self.cards,
            },
        )
        if self.last_claude_status.get("found"):
            self._emit_status_event(self.last_claude_status)

    def apply_config_patch(self, patch):
        prev_engine = self.cfg.get("engine")
        prev_model = self.cfg.get("model")
        merged = dict(self.cfg)
        merged.update(patch)
        self.cfg = save_config(merged)

        if self.cfg.get("engine") != prev_engine or self.cfg.get("model") != prev_model:
            clear_cache()

        hwnd = int(self.winId())
        is_dark = self.cfg.get("theme") == "dark"
        apply_win11_dwm(hwnd, dark_mode=is_dark)
        self.web.page().setBackgroundColor(QColor("#141416" if is_dark else "#F2F2F7"))
        set_window_topmost(hwnd, bool(self.cfg.get("alwaysOnTop", True)))

        self._last_dock_tuple = None
        if self.cfg.get("dockToClaude") and self.last_claude_status.get("found"):
            self._sync_dock_position(self.last_claude_status)

        self.bridge.emit_event("config", self.cfg)

    def _on_toggle_enabled_hotkey(self):
        next_val = not self.cfg.get("enabled", True)
        self.apply_config_patch({"enabled": next_val})
        self.bridge.emit_event("toast", {"text": "已开启 Claudia" if next_val else "已暂停 Claudia", "ms": 1800})

    # -----------------------------------------------------------------------
    # Daily Owl Icon Rotation
    # -----------------------------------------------------------------------

    def _apply_owl_icon(self, sync_shortcut=False, toast=None):
        idx, info = get_icon_info(self._icon_idx)
        self._icon_idx = idx
        if os.path.exists(info["ico"]):
            icon = QIcon(info["ico"])
            self.setWindowIcon(icon)
            QApplication.instance().setWindowIcon(icon)
        if sync_shortcut and os.path.exists(info["ico"]):
            sync_desktop_shortcut_icon(info["ico"])
        self.bridge.emit_event(
            "icon",
            {
                "pngUrl": _file_url(info["png64"]),
                "label": info["label"],
                "toast": toast,
            },
        )

    def cycle_owl_icon_manual(self):
        self._icon_idx = (self._icon_idx + 1) % len(OWL_ICONS)
        _, info = get_icon_info(self._icon_idx)
        self._apply_owl_icon(sync_shortcut=True, toast=f"已切换：{info['label']}（每日零点自动轮换）")

    def _check_daily_icon_rotation(self):
        today = datetime.date.today()
        if today != self._icon_date:
            self._icon_date = today
            self._icon_idx = get_daily_icon_index(today)
            _, info = get_icon_info(self._icon_idx)
            self._apply_owl_icon(sync_shortcut=True, toast=f"新的一天！已自动换为：{info['label']}")

    # -----------------------------------------------------------------------
    # Dual-Pane Sidebar & Physical-Pixel Docking
    # -----------------------------------------------------------------------

    def _set_side_pane_visible(self, visible):
        visible = bool(visible)
        if visible == self._side_pane_visible:
            return
        self._side_pane_visible = visible
        self.bridge.emit_event("sideVisible", {"visible": visible})
        self._last_dock_tuple = None
        if self.cfg.get("dockToClaude") and self.last_claude_status.get("found"):
            self._sync_dock_position(self.last_claude_status)
        else:
            target_w = 860 if visible else 470
            self.resize(target_w, max(640, self.height()))

    def toggle_side_pane_manual(self):
        next_vis = not self._side_pane_visible
        self._manual_side_override = next_vis
        self._set_side_pane_visible(next_vis)

    def _sync_dock_position(self, status):
        if not self.cfg.get("dockToClaude", True):
            return
        if not status.get("found") or status.get("isMinimized"):
            return
        rect = status.get("rect") or {}
        work = status.get("workArea") or {}
        if not rect or not work:
            return

        # Scale physical width neatly to monitor DPI
        dpr = max(1.0, float(self.devicePixelRatioF()))
        desired_w = int((860 if self._side_pane_visible else 460) * dpr)
        max_allowed_w = max(int(420 * dpr), int(work["width"] * 0.48))
        w = min(desired_w, max_allowed_w)
        h = max(int(540 * dpr), min(work["height"], rect["height"]))
        y = max(work["top"], min(work["bottom"] - h, rect["top"]))

        space_right = work["right"] - rect["right"]
        x = rect["right"] if space_right >= w else (work["right"] - w)

        geom_tuple = (int(x), int(y), int(w), int(h))
        if geom_tuple != self._last_dock_tuple:
            self._last_dock_tuple = geom_tuple
            move_window_physical(int(self.winId()), *geom_tuple)

    # -----------------------------------------------------------------------
    # Background UIA Polling, Keyboard Hook & Clipboard Watcher
    # -----------------------------------------------------------------------

    def _start_background_services(self):
        threading.Thread(target=self._init_uia_and_poll, name="ClaudiaUiaPoller", daemon=True).start()

        self.kb_hook = ClaudeKeyboardHook(
            should_intercept_enter=self._fast_should_intercept_enter,
            callbacks={
                "on_enter": lambda: self._handle_claude_send(force=False, preview_only=False),
                "on_alt_enter": lambda: self._handle_claude_send(force=True, preview_only=False),
                "on_preview": lambda: self._handle_claude_send(force=True, preview_only=True),
                "on_toggle_enabled": lambda: self.bridge._internalToggleEnabled.emit(),
                "on_translate_clipboard": lambda: self.bridge._internalTranslateClip.emit(),
            },
        )
        self.kb_hook.start()

    def _fast_should_intercept_enter(self):
        return bool(
            self.cfg.get("enabled", True)
            and self.cfg.get("enterToTranslate", True)
            and not self.is_sending
        )

    def _init_uia_and_poll(self):
        try:
            self.uia.start()
        except Exception as e:
            self.bridge.emit_event("activity", {"text": f"UIA 启动失败: {e}", "clearAfter": 5.0})
            return

        last_scan_ts = 0.0
        while not self._stop_event.is_set():
            try:
                status = self.uia.call("status")
                self.last_claude_status = status or {"found": False}
                if self.last_claude_status.get("isForeground"):
                    self.last_claude_active_ts = time.time()
                self.bridge._internalStatus.emit(self.last_claude_status)

                now = time.time()
                if self.last_claude_status.get("found") and not self.last_claude_status.get("isMinimized"):
                    if self.cfg.get("enabled") and self.cfg.get("autoCaptureReplies") and (now - last_scan_ts >= 1.3):
                        last_scan_ts = now
                        self._check_new_replies_from_uia(manual=False, filter_pane=None)
            except Exception:
                pass
            self._stop_event.wait(0.32)

    def _emit_status_event(self, payload):
        found = bool(payload.get("found"))
        has_side = bool(payload.get("hasSideChat"))
        t_label = payload.get("targetLabel") or "主聊天框"
        side_tag = " · 双栏同步" if (has_side and self._side_pane_visible) else ""
        text = f"已连接 · {t_label}{side_tag}" if found else "未检测到官方 Claude"
        self.bridge.emit_event(
            "status",
            {
                "found": found,
                "text": text,
                "activePane": self._active_pane,
                "sideVisible": self._side_pane_visible,
            },
        )

    def _on_claude_status(self, payload):
        found = bool(payload.get("found"))
        if found:
            has_side = bool(payload.get("hasSideChat"))
            self._active_pane = payload.get("activePane") or "main"

            if self.cfg.get("autoSplitSideChat", True):
                if self._manual_side_override is not None and has_side == self._manual_side_override:
                    self._manual_side_override = None
                if self._manual_side_override is None:
                    self._set_side_pane_visible(has_side)

            self._sync_dock_position(payload)
        self._emit_status_event(payload)

    # -----------------------------------------------------------------------
    # Card Management & Translation Workers
    # -----------------------------------------------------------------------

    def _on_add_card(self, pane_id, card):
        pane = "side" if pane_id == "side" else "main"
        if pane == "side" and not self._side_pane_visible:
            self._set_side_pane_visible(True)
        self.cards[pane].append(card)
        if len(self.cards[pane]) > 40:
            self.cards[pane] = self.cards[pane][-40:]
        self.bridge.emit_event("cards", {"pane": pane, "cards": self.cards[pane]})

    def _on_rerender_pane(self, pane_id):
        pane = "side" if pane_id == "side" else "main"
        self.bridge.emit_event("cards", {"pane": pane, "cards": self.cards[pane]})

    def clear_pane_cards(self, pane_id):
        pane = "side" if pane_id == "side" else "main"
        self.cards[pane] = []

    def copy_to_clipboard(self, text, notice="已复制"):
        self.ignore_clip_until = time.time() + 1.2
        QApplication.clipboard().setText(text)
        self.bridge.emit_event("toast", {"text": notice, "ms": 1800})

    def retranslate_card(self, pane_id, card_idx):
        pane = "side" if pane_id == "side" else "main"
        if card_idx < 0 or card_idx >= len(self.cards[pane]):
            return
        card = self.cards[pane][card_idx]
        self.bridge.emit_event("activity", {"text": "正在重译...", "clearAfter": 0})

        def worker():
            try:
                clear_cache()
                en_segs = [s for s in card.get("segments", []) if s["type"] == "text" and has_translatable_english(s.get("en", ""))]
                if en_segs:
                    res = translate_batch([s["en"] for s in en_segs], src="en", dst="zh", config=self.cfg)
                    for seg, zh in zip(en_segs, res["translations"]):
                        seg["zh"] = zh
                    eng = ENGINE_PRESETS.get(self.cfg["engine"], ENGINE_PRESETS["google"])["short"]
                    card["meta"] = f"重译 · {eng} · {res['elapsedMs']}ms"
                self.bridge._internalRerenderPane.emit(pane)
                self.bridge.emit_event("activity", {"text": "重译完成", "clearAfter": 2.0})
            except Exception as e:
                self.bridge.emit_event("activity", {"text": f"重译失败: {e}", "clearAfter": 4.0})

        threading.Thread(target=worker, daemon=True).start()

    def _normalize_scanned_msg(self, item):
        if isinstance(item, dict) and "segments" in item:
            return item.get("pane", "main"), item.get("segments") or []
        return "main", (item if isinstance(item, list) else [])

    def _check_new_replies_from_uia(self, manual=False, filter_pane=None):
        try:
            scan = self.uia.call("scan")
        except Exception as e:
            if manual:
                self.bridge.emit_event("activity", {"text": f"抓取失败: {e}", "clearAfter": 3.5})
            return

        if not scan or not scan.get("ok"):
            return
        if scan.get("isStreaming"):
            self._pending_replies.clear()
            self.bridge.emit_event("activity", {"text": "Claude 正在生成回复...", "clearAfter": 0})
            return

        raw_msgs = scan.get("assistantMessages") or []
        if not raw_msgs:
            if manual:
                self.bridge.emit_event("activity", {"text": "当前会话未检测到 Claude 回复", "clearAfter": 2.4})
            return

        parsed = [self._normalize_scanned_msg(m) for m in raw_msgs]

        if not self._startup_seeded and not manual:
            for pane, segs in parsed:
                self.seen_reply_hashes.add(_hash_text(f"{pane}::" + "\n".join(s.get("text", "") for s in segs)))
            self._startup_seeded = True
            return

        self._startup_seeded = True

        if manual:
            scoped = [(p, s) for p, s in parsed if (not filter_pane or p == filter_pane)]
            if not scoped:
                self.bridge.emit_event("activity", {"text": "该栏暂无 Claude 回复", "clearAfter": 2.2})
                return
            pane, segs = scoped[-1]
            self.seen_reply_hashes.add(_hash_text(f"{pane}::" + "\n".join(s.get("text", "") for s in segs)))
            self._translate_segments_to_card(segs, pane=pane, source_label="手动抓取")
            return

        now = time.time()
        current_unseen = {}
        for pane, segs in parsed:
            h = _hash_text(f"{pane}::" + "\n".join(s.get("text", "") for s in segs))
            if h not in self.seen_reply_hashes:
                current_unseen[h] = (pane, segs)

        for old_h in list(self._pending_replies.keys()):
            if old_h not in current_unseen:
                del self._pending_replies[old_h]

        for h, (pane, segs) in current_unseen.items():
            if h not in self._pending_replies:
                self._pending_replies[h] = (pane, now, segs)
            else:
                _, since, _ = self._pending_replies[h]
                if now - since >= 0.7:
                    del self._pending_replies[h]
                    self.seen_reply_hashes.add(h)
                    self._translate_segments_to_card(segs, pane=pane, source_label="自动抓取")

    def _translate_segments_to_card(self, raw_segments, pane="main", source_label="自动抓取"):
        segments = []
        to_idx, to_txt = [], []
        for s in raw_segments:
            kind = s.get("type", "text")
            txt = (s.get("text") or "").strip()
            if not txt:
                continue
            if kind == "code":
                segments.append({"type": "code", "lang": s.get("lang", ""), "text": txt})
            else:
                entry = {"type": "text", "en": txt, "zh": txt}
                if has_translatable_english(txt):
                    to_idx.append(len(segments))
                    to_txt.append(txt)
                segments.append(entry)

        if not to_txt:
            if source_label != "自动抓取":
                self.bridge.emit_event("activity", {"text": "未检测到需要翻译的英文", "clearAfter": 2.2})
            return

        pane_cn = "侧边栏" if pane == "side" else "主聊天"
        self.bridge.emit_event("activity", {"text": f"正在翻译{pane_cn}回复 ({len(to_txt)} 段)...", "clearAfter": 0})
        try:
            res = translate_batch(to_txt, src="en", dst="zh", config=self.cfg)
            for idx, zh in zip(to_idx, res["translations"]):
                segments[idx]["zh"] = zh
            eng = ENGINE_PRESETS.get(self.cfg["engine"], ENGINE_PRESETS["google"])["short"]
            card = {
                "kind": "reply",
                "meta": f"{source_label} · {eng} · {res['elapsedMs']}ms",
                "segments": segments,
            }
            self.bridge._internalAddCard.emit(pane, card)
            self.bridge.emit_event("activity", {"text": f"已翻译{pane_cn}回复 ({res['elapsedMs']}ms)", "clearAfter": 2.5})
        except Exception as e:
            self.bridge._internalAddCard.emit(pane, {"kind": "error", "message": f"回复翻译失败：{e}"})
            self.bridge.emit_event("activity", {"text": "翻译失败", "clearAfter": 3.0})

    def _handle_claude_send(self, force=False, preview_only=False):
        if not self.sending_lock.acquire(blocking=False):
            return
        self.is_sending = True
        try:
            inp = self.uia.call("read_input")
            ime_open = bool(inp and inp.get("imeOpen"))
            focused = bool(inp and inp.get("isPromptFocused"))
            input_kind = (inp.get("inputKind") or "prompt") if inp else "prompt"
            pane = (inp.get("pane") or "main") if inp else "main"
            text = (inp.get("text") or "").strip() if inp else ""
            target_label = (inp.get("targetLabel") or "主聊天框") if inp else "主聊天框"
            has_rich = bool(inp and inp.get("hasRichNodes"))
            chinese_runs = [r for r in (inp.get("chineseRuns") or []) if r and contains_chinese(r)] if inp else []

            if not force:
                if ime_open or not focused or not text or not contains_chinese(text):
                    self.uia.call("raw_enter")
                    return
            else:
                if not text or not contains_chinese(text):
                    self.bridge.emit_event("activity", {"text": f"{target_label}中未检测到中文", "clearAfter": 2.0})
                    return

            self.bridge.emit_event("activity", {"text": f"正在中译英 ({target_label})...", "clearAfter": 0})

            replacements = []
            if input_kind == "prompt" and has_rich and chinese_runs:
                batch_res = translate_batch(chinese_runs, src="zh", dst="en", config=self.cfg)
                for orig_run, trans_run in zip(chinese_runs, batch_res.get("translations") or []):
                    if trans_run and trans_run.strip():
                        replacements.append({"original": orig_run, "translated": trans_run.strip()})
                en_text = "\n".join(r["translated"] for r in replacements)
                zh_display = "\n".join(chinese_runs)
                elapsed = batch_res.get("elapsedMs", 0)
            else:
                res = translate_text(text, src="zh", dst="en", config=self.cfg)
                en_text = (res.get("translation") or "").strip()
                zh_display = text
                elapsed = res.get("elapsedMs", 0)

            if not en_text:
                raise RuntimeError("翻译返回为空")

            should_send = (not preview_only) and (not bool(self.cfg.get("previewBeforeSend", False)))
            self.ignore_clip_until = time.time() + 1.5
            send_res = self.uia.call("send_input", text=en_text, send=should_send, replacements=replacements, preferredPane="")
            if not send_res or not send_res.get("ok"):
                raise RuntimeError(send_res.get("error") if send_res else "写入 Claude 输入框失败")

            sent_kind = send_res.get("inputKind") or input_kind
            sent_pane = send_res.get("pane") or pane
            sent_target = send_res.get("targetLabel") or target_label
            eng = ENGINE_PRESETS.get(self.cfg["engine"], ENGINE_PRESETS["google"])["short"]

            if should_send:
                card_kind = "comment" if sent_kind == "comment" else "sent"
                meta_str = f"{eng} · {elapsed}ms" if sent_kind == "comment" else f"{sent_target} · {eng} · {elapsed}ms"
                self.bridge._internalAddCard.emit(
                    sent_pane,
                    {"kind": card_kind, "meta": meta_str, "zh": zh_display, "en": en_text},
                )
                verb = "已译英并添加划词注释" if sent_kind == "comment" else f"已译英发送到{sent_target}"
                self.bridge.emit_event("activity", {"text": f"{verb} ({elapsed}ms)", "clearAfter": 2.5})
            else:
                self.bridge.emit_event("activity", {"text": f"已在{sent_target}预览英文，按 Enter 提交", "clearAfter": 3.0})
        except Exception as e:
            self.bridge._internalAddCard.emit(self._active_pane, {"kind": "error", "message": f"中译英失败：{e}"})
            self.bridge.emit_event("activity", {"text": "中译英失败，原中文已保留", "clearAfter": 3.5})
        finally:
            self.is_sending = False
            self.sending_lock.release()

    def send_from_pane_input(self, pane_id, text):
        pane = "side" if pane_id == "side" else "main"

        def worker():
            try:
                pane_cn = "侧边栏聊天" if pane == "side" else "主聊天框"
                if contains_chinese(text):
                    self.bridge.emit_event("activity", {"text": f"正在中译英发送到{pane_cn}...", "clearAfter": 0})
                    res = translate_text(text, src="zh", dst="en", config=self.cfg)
                    en_text = res["translation"].strip()
                    elapsed = res["elapsedMs"]
                else:
                    en_text = text
                    elapsed = 0

                self.ignore_clip_until = time.time() + 1.5
                send_res = self.uia.call("send_input", text=en_text, send=True, preferredPane=pane)
                if not send_res or not send_res.get("ok"):
                    raise RuntimeError(send_res.get("error") if send_res else "未找到 Claude 窗口")

                eng = ENGINE_PRESETS.get(self.cfg["engine"], ENGINE_PRESETS["google"])["short"]
                self.bridge._internalAddCard.emit(
                    pane, {"kind": "sent", "meta": f"Claudia 直发 · {eng} · {elapsed}ms", "zh": text, "en": en_text}
                )
                self.bridge.emit_event("activity", {"text": f"已发送到{pane_cn}", "clearAfter": 2.2})
            except Exception as e:
                self.bridge._internalAddCard.emit(pane, {"kind": "error", "message": f"发送失败：{e}"})
                self.bridge.emit_event("activity", {"text": "发送失败", "clearAfter": 3.0})

        threading.Thread(target=worker, daemon=True).start()

    def _poll_clipboard(self):
        try:
            seq = get_clipboard_seq()
            if seq != self.last_clip_seq:
                self.last_clip_seq = seq
                if (
                    self.cfg.get("enabled")
                    and self.cfg.get("autoClipboardTranslate")
                    and time.time() > self.ignore_clip_until
                    and (is_claude_foreground() or (time.time() - self.last_claude_active_ts < 4.0))
                ):
                    text = get_clipboard_text().strip()
                    if text and len(text) >= 12 and has_translatable_english(text):
                        h = _hash_text("clip:" + text)
                        if h not in self.seen_reply_hashes:
                            self.seen_reply_hashes.add(h)
                            segs = parse_markdown_segments(text)
                            target_pane = self._active_pane if self._side_pane_visible else "main"
                            threading.Thread(
                                target=self._translate_segments_to_card,
                                args=(segs, target_pane, "复制 Markdown"),
                                daemon=True,
                            ).start()
        except Exception:
            pass

    def manual_scan_reply(self, pane_id=None):
        self.bridge.emit_event("activity", {"text": "正在抓取回复...", "clearAfter": 0})
        threading.Thread(
            target=self._check_new_replies_from_uia,
            kwargs={"manual": True, "filter_pane": pane_id},
            daemon=True,
        ).start()

    def translate_clipboard_now(self):
        text = get_clipboard_text().strip()
        if not text:
            self.bridge.emit_event("toast", {"text": "剪贴板为空", "ms": 1800})
            return
        segs = parse_markdown_segments(text)
        target_pane = self._active_pane if self._side_pane_visible else "main"
        threading.Thread(target=self._translate_segments_to_card, args=(segs, target_pane, "剪贴板翻译"), daemon=True).start()

    def launch_claude(self):
        self.bridge.emit_event("activity", {"text": "正在启动官方 Claude...", "clearAfter": 3.0})
        threading.Thread(target=lambda: self.uia.call("launch_claude"), daemon=True).start()

    def test_engine_async(self, raw_draft_json):
        def worker():
            try:
                draft = normalize_config(json.loads(raw_draft_json))
                res = translate_text("你好，请简单解释一下量子计算的核心原理。", src="zh", dst="en", config=draft)
                self.bridge.emit_event(
                    "testResult",
                    {"ok": True, "message": f"✓ 连接成功 ({res['elapsedMs']}ms)\n译文：{res['translation']}"},
                )
            except Exception as e:
                self.bridge.emit_event("testResult", {"ok": False, "message": f"✗ 测试失败：{e}"})

        threading.Thread(target=worker, daemon=True).start()

    def closeEvent(self, event):
        self._stop_event.set()
        self.clip_timer.stop()
        self.icon_timer.stop()
        if self.kb_hook:
            try:
                self.kb_hook.stop()
            except Exception:
                pass
        try:
            self.uia.close()
        except Exception:
            pass
        super().closeEvent(event)


def main():
    set_windows_app_id("Claudia.AppleUI.Companion")
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("Claudia")
    win = ClaudiaWindow(start_services=True)
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
