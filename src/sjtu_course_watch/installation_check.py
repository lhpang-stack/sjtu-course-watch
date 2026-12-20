"""User-initiated offline diagnostics for the installed Windows application."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from .startup_ui import read_locale


_LABELS = {
    "zh-CN": ("SJTU选课助手  本机自检", "内置浏览器、本机连接和离线翻译检查通过。未连接学校，也未测试铃声。",
              "本机自检未通过。请确认程序文件完整，再重新运行自检。"),
    "zh-TW": ("SJTU選課助手  本機自檢", "內建瀏覽器、本機連線和離線翻譯檢查通過。未連線至學校，也未測試鈴聲。",
              "本機自檢未通過。請確認程式檔案完整，再重新執行自檢。"),
    "en": ("SJTU Course Watch  Offline check", "The embedded browser, local connection and offline translation passed. School access and audio were not tested.",
           "Offline check failed. Check that the application files are complete and try again."),
}


LIGHT_SHELL_CHECK = "native chrome uses light background"

_REQUIRED = {
    "connection": {"native transport connected", "isolated reader installed",
                   "school session uses isolated private storage", "school page untouched during check"},
    "dashboard": {"embedded dashboard loads without external browser", "dashboard renders monitoring view",
                  "dashboard cannot access school native channel", "native tabs follow English interface",
                  LIGHT_SHELL_CHECK},
    "translation": {"offline models bundled", "native traditional translation bundled",
                    "English inference works locally", "English preserves course identifiers",
                    "only the English model is bundled"},
}

_HINTS = {
    "connection": ("本机连接或会话隔离检查失败。", "本機連線或工作階段隔離檢查失敗。", "Local connection or session isolation failed."),
    "dashboard": ("内置浏览器或助手界面未正常加载。", "內建瀏覽器或助手介面未正常載入。", "The embedded browser or dashboard failed to load."),
    "translation": ("离线翻译组件未正常工作。", "離線翻譯元件未正常運作。", "Offline translation failed."),
    "timeout": ("自检超时，请稍后重试。", "自檢逾時，請稍後重試。", "The check timed out. Try again later."),
    "incomplete": ("未取得完整的自检结果。", "未取得完整的自檢結果。", "The check did not return a complete report."),
    "startup": ("无法启动或完成自检。", "無法啟動或完成自檢。", "The check could not start or finish."),
}


def _diagnosis(result, returncode):
    if (not isinstance(result, dict) or result.get("product") != "sjtu-course-watch"
            or result.get("schoolRequestsMade") is not False or not isinstance(result.get("checks"), list)):
        return "incomplete"
    verified = set()
    for item in result["checks"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            return "incomplete"
        name = item["name"]
        if item.get("passed") is not True:
            if name == "desktop check completed within deadline":
                return "timeout"
            if name.startswith("offline translation engine "):
                return "translation"
            return next((key for key, names in _REQUIRED.items() if name in names), "startup")
        verified.add(name)
    if not all(names <= verified for names in _REQUIRED.values()):
        return "incomplete"
    return None if result.get("passed") is True and returncode == 0 else "startup"


def diagnose_installation(binary):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PYTHON", "SJTU_TRANSLATION", "QTWEBENGINE_"))}
    env.update(QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu",
               PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        with tempfile.TemporaryDirectory(prefix="sjtu-offline-", ignore_cleanup_errors=True) as tmp:
            report = Path(tmp) / "check.json"
            process = subprocess.run([str(binary), "--desktop-check", str(report)], cwd=tmp,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, timeout=90, env=env)
            if not report.is_file():
                return "startup" if process.returncode else "incomplete"
            return _diagnosis(json.loads(report.read_text(encoding="utf-8")), process.returncode)
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError:
        return "startup"
    except (ValueError, RecursionError):
        return "incomplete"


def check_installation(binary):
    return diagnose_installation(binary) is None


def show_result(runtime):
    from .platform_services import show_windows_message
    locale = read_locale(runtime)
    title, success, failure = _LABELS[locale]
    problem = diagnose_installation(sys.executable)
    if problem:
        hint = _HINTS[problem][("zh-CN", "zh-TW", "en").index(locale)]
        show_windows_message(hint + "\n" + failure, title, error=True)
        return 1
    show_windows_message(success, title, error=False)
    return 0
