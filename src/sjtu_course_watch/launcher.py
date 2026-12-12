"""Entry point for the downloadable app and source development edition."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

from .platform_paths import export_extension, runtime_path
from .version import VERSION, PROTOCOL

PRODUCT = "sjtu-course-watch"

DEFAULT_PORT = 17321


class LaunchError(RuntimeError):
    pass


def endpoint(port=DEFAULT_PORT):
    return f"http://127.0.0.1:{port}"


def probe(port=DEFAULT_PORT):
    """Return matching service state, None for a free port; reject collisions."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(endpoint(port) + "/api/health", timeout=1) as response:
            data = json.loads(response.read(16_384))
        if not isinstance(data, dict) or data.get("product") != PRODUCT:
            raise LaunchError(f"本机端口 {port} 已被旧版观察台或其他程序使用。请在原观察台停止监测并关闭本机程序，然后重新打开本应用。")
        if data.get("version") != VERSION or data.get("protocol") != PROTOCOL:
            raise LaunchError(f"本机正在运行其他版本的观察台（{str(data.get('version', '未知'))[:30]}）。请先在原观察台关闭本机程序，再打开本应用。")
        return data
    except LaunchError:
        raise
    except (OSError, ValueError):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.3):
                raise LaunchError(f"本机端口 {port} 已被占用或服务尚未就绪。请先检查现有观察台；本应用没有替换正在运行的程序。")
        except ConnectionRefusedError:
            return None
        except LaunchError:
            raise
        except TimeoutError:
            # A connect timeout does not prove the loopback port is occupied.
            # Windows may time out instead of refusing an unused port. Confirm
            # that this process could bind it, without replacing any listener.
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
                    if sys.platform == "win32":
                        candidate.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                    candidate.bind(("127.0.0.1", port))
                return None
            except OSError as exc:
                raise LaunchError(f"本机端口 {port} 连接超时且无法独占绑定，可能被占用或受到系统限制。本程序未关闭任何已有实例：{exc}") from exc
        except OSError as exc:
            raise LaunchError(f"无法检查本机连接：{exc}") from exc


def child_command(runtime, port, no_audio):
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--serve"]
    else:
        command = [sys.executable, "-X", "utf8", "-m", "sjtu_course_watch", "--serve"]
    command += ["--runtime", str(runtime), "--port", str(port)]
    if no_audio:
        command.append("--no-audio")
    return command


def start_background(runtime, port=DEFAULT_PORT, no_audio=False):
    state = probe(port)
    if state:
        return state
    runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
    log_fd = os.open(runtime / "server.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        source_root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = source_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    with os.fdopen(log_fd, "ab") as log:
        process = subprocess.Popen(child_command(runtime, port, no_audio), cwd=runtime,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   start_new_session=True, env=env,
                                   creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise LaunchError(f"本机程序启动失败。诊断记录：{runtime / 'server.log'}")
        try:
            state = probe(port)
        except LaunchError:
            state = None  # HTTP can briefly lag behind the listening socket.
        if state:
            (runtime / "server.pid").write_text(str(process.pid), encoding="ascii")
            return state
        time.sleep(.25)
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    raise LaunchError(f"本机程序启动超时。诊断记录：{runtime / 'server.log'}")


def open_dashboard(port=DEFAULT_PORT):
    url = endpoint(port)
    if sys.platform == "darwin":
        result = subprocess.run(["/usr/bin/open", "-a", "Google Chrome", url], check=False)
        if result.returncode:
            subprocess.run(["/usr/bin/open", url], check=False)
    else:
        import webbrowser
        webbrowser.open(url)


def display_error(message, headless=False, title="SJTU选课助手未启动"):
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    if sys.platform == "win32" and not headless:
        from .platform_services import show_launch_error
        show_launch_error(message, title)
    if sys.platform == "darwin" and not headless:
        escaped = message.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
        subprocess.run(["/usr/bin/osascript", "-e", f'display alert "{title}" message "{escaped}" as critical'], check=False)


def main(argv=None):
    # Frozen Windows executables do not inherit the source launcher -X utf8.
    # Logs must still accept Chinese on machines with a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="SJTU选课助手")
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--headless", action="store_true", help="启动本机服务，不打开浏览器")
    parser.add_argument("--desktop", action="store_true", help="启动独立客户端（默认）")
    parser.add_argument("--self-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--desktop-check", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--runtime", type=Path, default=runtime_path(), help="个人运行数据目录")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="本机端口；浏览器连接默认使用 17321")
    parser.add_argument("--no-audio", action="store_true", help="测试时禁用本机声音")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    if args.self_check:
        if sys.platform != "win32" or not getattr(sys, "frozen", False):
            parser.error("--self-check requires the installed Windows app")
        from .installation_check import show_result
        return show_result(args.runtime)
    if args.desktop_check:
        from .desktop_check import run_check
        return run_check(args.desktop_check)
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    runtime = args.runtime.expanduser().resolve()
    try:
        if args.desktop or not (args.serve or args.headless):
            if args.serve or args.headless:
                parser.error("--desktop cannot be combined with --serve or --headless")
            from .desktop import run_desktop
            return run_desktop(runtime, args.port, args.no_audio)
        if not args.serve:
            probe(args.port)  # Check before modifying exports or spawning a process.
        extension = export_extension(runtime)
        os.environ["SJTU_WATCH_EXTENSION_PATH"] = str(extension)
        if args.serve:
            from . import server
            command = ["--runtime", str(runtime), "--port", str(args.port)]
            if args.no_audio:
                command.append("--no-audio")
            server.main(command)
        else:
            start_background(runtime, args.port, args.no_audio)
            if not args.headless:
                open_dashboard(args.port)
        return 0
    except (LaunchError, OSError, RuntimeError, ImportError, ValueError) as exc:
        from .startup_ui import error_text, read_locale
        if args.headless or args.serve:
            display_error(str(exc), True)
        else:
            title, message = error_text(runtime, read_locale(runtime), str(exc),
                                        isinstance(exc, LaunchError), port=args.port)
            display_error(message, title=title)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
