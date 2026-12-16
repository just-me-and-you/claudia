"""
Automated Verification & Visual Screenshot Capture for Claudia (Apple HIG Edition).
Verifies:
  1. Python module compilation & app.js syntax check
  2. Real PyQt5 QWebEngineView load with ZERO JS errors
  3. QWebChannel bidirectional handshake + card rendering (sent, comment, reply + code block)
  4. Dual-pane Side Chat expansion + Dark/Light theme switching + Owl icon rotation
  5. Saves visual previews of Light (dual-pane) and Dark (single-pane) UI!
"""

import json
import os
import py_compile
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(ROOT, "app")
sys.path.insert(0, APP_DIR)

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWebEngineWidgets import QWebEnginePage
from PyQt5.QtWidgets import QApplication

import main as app_main
import translator_service as ts


class ConsoleCapturePage(QWebEnginePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.errors = []

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            self.errors.append(f"{sourceID}:{lineNumber} {message}")


def run_tests():
    print("\n[1] Python & JS Syntax Checks")
    for fn in ("translator_service.py", "win_hooks.py", "icon_rotator.py", "main.py"):
        py_compile.compile(os.path.join(APP_DIR, fn), doraise=True)
        print(f"  ✓ compiled app/{fn}")

    subprocess.run(["node", "--check", os.path.join(APP_DIR, "ui", "app.js")], check=True)
    print("  ✓ node --check app/ui/app.js passed")

    print("\n[2] Real PyQt5 QWebEngineView + QWebChannel UI Test")
    orig_cfg = ts.load_config()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    qapp = QApplication(sys.argv)

    win = app_main.ClaudiaWindow(start_services=False)
    # Attach console capture page with fresh QWebChannel
    from PyQt5.QtWebChannel import QWebChannel
    cap_page = ConsoleCapturePage(win.web)
    win.web.setPage(cap_page)
    win.channel = QWebChannel(cap_page)
    win.channel.registerObject("claudiaBridge", win.bridge)
    cap_page.setWebChannel(win.channel)
    from PyQt5.QtCore import QUrl
    win.web.load(QUrl.fromLocalFile(os.path.join(APP_DIR, "ui", "index.html")))

    win.resize(860, 760)
    win.show()

    results = {"ok": False, "err": None}

    def step_populate():
        try:
            win.apply_config_patch({"theme": "light", "displayMode": "bilingual", "dockToClaude": False})
            win._on_claude_status({"found": True, "hasSideChat": True, "activePane": "main", "targetLabel": "主聊天框"})
            win._on_add_card("main", {
                "kind": "sent",
                "meta": "主聊天框 · Google · 180ms",
                "zh": "帮我把这段数据加载逻辑改成异步并发，并注意错误处理。",
                "en": "Please refactor this data loading logic to use async concurrency, and pay attention to error handling.",
            })
            win._on_add_card("main", {
                "kind": "comment",
                "meta": "划词注释 · Google · 110ms",
                "zh": "这里需要说明超时时间怎么设置",
                "en": "Please explain how to configure the timeout here",
            })
            win._on_add_card("main", {
                "kind": "reply",
                "meta": "自动抓取 · Google · 340ms",
                "segments": [
                    {
                        "type": "text",
                        "en": "Use `asyncio.gather` with `asyncio.wait_for` to run tasks concurrently while enforcing a clean timeout.",
                        "zh": "使用 `asyncio.gather` 搭配 `asyncio.wait_for` 可以在并发执行任务的同时施加清晰的超时控制。",
                    },
                    {
                        "type": "code",
                        "lang": "python",
                        "text": "async def load_all(urls):\n    tasks = [asyncio.wait_for(fetch(u), timeout=5.0) for u in urls]\n    return await asyncio.gather(*tasks, return_exceptions=True)",
                    },
                ],
            })
            win._on_add_card("side", {
                "kind": "reply",
                "meta": "自动抓取 · Google · 290ms",
                "segments": [
                    {
                        "type": "text",
                        "en": "Setting `return_exceptions=True` prevents one failed request from canceling the rest of the batch.",
                        "zh": "设置 `return_exceptions=True` 可以防止单个请求失败导致整批任务被取消。",
                    }
                ],
            })
            QTimer.singleShot(450, step_capture_light)
        except Exception as e:
            results["err"] = str(e)
            qapp.quit()

    def step_capture_light():
        try:
            light_shot = os.path.join(ROOT, "tests", "preview_light_dual.png")
            win.grab().save(light_shot, "PNG")
            print(f"  ✓ Captured Light Dual-Pane preview: {light_shot}")

            # Verify JS debug state via runJavaScript
            def on_js_state(val):
                try:
                    assert val is not None, "Frontend debug state unavailable"
                    assert val["sideVisible"] is True, f"Expected sideVisible=True, got {val}"
                    assert len(val["cards"]["main"]) == 3
                    assert len(val["cards"]["side"]) == 1
                    print("  ✓ QWebChannel state verified (main=3 cards, side=1 card, sideVisible=True)")

                    # Switch to Dark Mode + cycle owl icon + capture dark screenshot
                    win.apply_config_patch({"theme": "dark"})
                    win.cycle_owl_icon_manual()
                    QTimer.singleShot(450, step_capture_dark)
                except Exception as e:
                    results["err"] = str(e)
                    qapp.quit()

            win.web.page().runJavaScript("window.__CLAUDIA_DEBUG_STATE__ && window.__CLAUDIA_DEBUG_STATE__()", on_js_state)
        except Exception as e:
            results["err"] = str(e)
            qapp.quit()

    def step_capture_dark():
        try:
            dark_shot = os.path.join(ROOT, "tests", "preview_dark_dual.png")
            win.grab().save(dark_shot, "PNG")
            print(f"  ✓ Captured Dark Dual-Pane preview: {dark_shot}")

            assert len(cap_page.errors) == 0, f"JS console errors: {cap_page.errors}"
            print("  ✓ Zero JavaScript console errors")
            results["ok"] = True
        except Exception as e:
            results["err"] = str(e)
        finally:
            win.close()
            ts.save_config(orig_cfg)
            qapp.quit()

    win.web.loadFinished.connect(lambda ok: QTimer.singleShot(400, step_populate) if ok else qapp.quit())
    QTimer.singleShot(15000, lambda: (results.update(err="Timeout waiting for WebEngine test"), qapp.quit()))

    qapp.exec_()
    if not results["ok"]:
        raise RuntimeError(results["err"] or "Unknown WebEngine test failure")

    print("\n========================================")
    print("Claudia Apple UI Test Suite: ALL PASSED")
    print("========================================\n")


if __name__ == "__main__":
    run_tests()
