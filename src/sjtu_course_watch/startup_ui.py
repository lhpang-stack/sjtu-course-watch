"""Small offline startup messages, available before Qt or models can load."""
from pathlib import Path

MESSAGES = {
    'zh-CN': ('SJTU选课助手未启动', '无法启动应用。请检查安装是否完整，并查看下方错误记录。', '无法建立本机连接。请先退出已有助手程序，再重新启动。'),
    'zh-TW': ('SJTU選課助手未啟動', '無法啟動應用程式。請確認安裝完整，並查看下方錯誤記錄。', '無法建立本機連線。請先結束已有助手程式，再重新啟動。'),
    'en': ('SJTU Course Watch could not start', 'The app could not start. Check that the installation is complete and review the error log below.', 'The local connection could not be established. Quit any existing assistant instance, then try again.'),
    'fr': ('SJTU Course Watch n’a pas démarré', 'L’application n’a pas pu démarrer. Vérifiez que l’installation est complète et consultez le journal d’erreur ci-dessous.', 'La connexion locale n’a pas pu être établie. Quittez toute instance de l’assistant, puis réessayez.'),
}


def read_locale(runtime):
    try:
        with (Path(runtime) / 'ui-locale.txt').open(encoding='utf-8') as stream:
            value = stream.read(32).strip()
        return value if value in MESSAGES else 'zh-CN'
    except (OSError, UnicodeError):
        return 'zh-CN'


def save_locale(runtime, value):
    if value not in MESSAGES:
        return
    try:
        path = Path(runtime) / 'ui-locale.txt'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding='utf-8')
    except OSError:
        pass  # A preference must not interrupt monitoring.


def error_text(runtime, locale, message, connection=False, port=None):
    title, startup, local = MESSAGES.get(locale, MESSAGES['zh-CN'])
    text = local if connection else startup
    if connection and port is not None:
        text = connection_hint(locale, port)
    try:
        path = Path(runtime) / 'launch-error.log'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(message, encoding='utf-8')
        text += '\n\n' + str(path)
    except OSError:
        pass
    return title, text


def connection_hint(locale, port):
    return {
        "zh-CN": "无法连接已有窗口或使用本机端口 {port}。请先查看已打开的助手。如果正在监测，请保留原窗口。",
        "zh-TW": "無法連接現有視窗或使用本機連接埠 {port}。請先查看已開啟的助手。若正在監測，請保留原視窗。",
        "en": "Could not reach the existing window or use local port {port}. Check the open app. Keep it open if monitoring is active.",
        "fr": "Impossible de joindre la fenêtre existante ou d’utiliser le port local {port}. Vérifiez la fenêtre ouverte. Gardez-la ouverte si la surveillance est active.",
    }.get(locale, MESSAGES["zh-CN"][2]).format(port=port)
