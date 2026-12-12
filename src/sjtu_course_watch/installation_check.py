"""User-initiated offline diagnostics for the installed Windows application."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .startup_ui import read_locale


_LABELS = {
    "zh-CN": ("SJTU选课助手 · 本机自检", "内置浏览器、本机连接和离线翻译检查通过。未连接学校，也未测试铃声。",
              "本机自检未通过。请确认程序文件完整，再重新运行自检。"),
    "zh-TW": ("SJTU選課助手 · 本機自檢", "內建瀏覽器、本機連線和離線翻譯檢查通過。未連線至學校，也未測試鈴聲。",
              "本機自檢未通過。請確認程式檔案完整，再重新執行自檢。"),
    "en": ("SJTU Course Watch · Offline check", "The embedded browser, local connection and offline translation passed. School access and audio were not tested.",
           "Offline check failed. Check that the application files are complete and try again."),
}


def check_installation(binary):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PYTHON", "SJTU_TRANSLATION", "QTWEBENGINE_"))}
    env.update(QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu",
               PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        with tempfile.TemporaryDirectory(prefix="sjtu-offline-") as tmp:
            report = Path(tmp) / "check.json"
            process = subprocess.run([str(binary), "--desktop-check", str(report)], cwd=tmp,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, timeout=90, env=env)
            if process.returncode:
                return False
            result = json.loads(report.read_text(encoding="utf-8"))
            checks = result.get("checks")
            return (result.get("product") == "sjtu-course-watch" and result.get("passed") is True
                    and result.get("schoolRequestsMade") is False and isinstance(checks, list)
                    and bool(checks) and all(item.get("passed") is True for item in checks))
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return False


def show_result(runtime):
    from .platform_services import show_windows_message
    title, success, failure = _LABELS[read_locale(runtime)]
    passed = check_installation(sys.executable)
    show_windows_message(success if passed else failure, title, error=not passed)
    return 0 if passed else 1
