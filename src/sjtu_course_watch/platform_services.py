"""OS integration; course logic never touches native audio handles or shell code."""
from __future__ import annotations

from array import array
import base64
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import wave


def pcm_volume(data, percent):
    """Scale signed 16-bit little-endian PCM, without changing device volume."""
    if not 0 <= percent <= 100:
        raise ValueError("volume must be in 0..100")
    samples = array("h")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    samples = array("h", (round(sample * percent / 100) for sample in samples))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


class WaveFormat(ctypes.Structure):
    _pack_ = 2
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16),
                ("rate", ctypes.c_uint32), ("bytes_per_second", ctypes.c_uint32),
                ("alignment", ctypes.c_uint16), ("bits", ctypes.c_uint16),
                ("extra", ctypes.c_uint16)]


class WaveHeader(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_uint32),
                ("recorded", ctypes.c_uint32), ("user", ctypes.c_size_t),
                ("flags", ctypes.c_uint32), ("loops", ctypes.c_uint32),
                ("next", ctypes.c_void_p), ("reserved", ctypes.c_size_t)]


class WindowsWavePlayback:
    """Small Popen-compatible owner of one waveOut buffer and device handle."""
    stderr = None

    def __init__(self, path, percent, api=None):
        try:
            with wave.open(str(path), "rb") as source:
                if source.getsampwidth() != 2 or source.getcomptype() != "NONE":
                    raise OSError("Windows 铃声需要 16-bit PCM WAV")
                channels, rate, frames = source.getnchannels(), source.getframerate(), source.getnframes()
                raw = source.readframes(frames)
                if not frames or len(raw) != frames * channels * 2:
                    raise OSError("铃声文件为空或不完整。")
                data = pcm_volume(raw, percent)
        except (wave.Error, EOFError) as exc:
            raise OSError("铃声文件格式无效。") from exc
        self.api = api if api is not None else ctypes.WinDLL("winmm")
        if api is None:
            handle = ctypes.c_void_p
            definitions = {
                "waveOutOpen": [ctypes.POINTER(handle), ctypes.c_uint32, ctypes.POINTER(WaveFormat), ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint32],
                "waveOutPrepareHeader": [handle, ctypes.POINTER(WaveHeader), ctypes.c_uint32],
                "waveOutWrite": [handle, ctypes.POINTER(WaveHeader), ctypes.c_uint32],
                "waveOutUnprepareHeader": [handle, ctypes.POINTER(WaveHeader), ctypes.c_uint32],
                "waveOutReset": [handle], "waveOutClose": [handle]}
            for name, arguments in definitions.items():
                function = getattr(self.api, name)
                function.argtypes, function.restype = arguments, ctypes.c_uint32
        self.lock = threading.RLock()
        self.handle = ctypes.c_void_p()
        self.buffer = ctypes.create_string_buffer(data)
        self.header = WaveHeader(ctypes.cast(self.buffer, ctypes.c_void_p), len(data), 0, 0, 0, 0, None, 0)
        self.format = WaveFormat(1, channels, rate, rate * channels * 2, channels * 2, 16, 0)
        self.prepared = False
        self.returncode = None
        self._check(self.api.waveOutOpen(ctypes.byref(self.handle), 0xFFFFFFFF, ctypes.byref(self.format), 0, 0, 0), "open")
        try:
            self._check(self.api.waveOutPrepareHeader(self.handle, ctypes.byref(self.header), ctypes.sizeof(self.header)), "prepare")
            self.prepared = True
            self._check(self.api.waveOutWrite(self.handle, ctypes.byref(self.header), ctypes.sizeof(self.header)), "write")
        except Exception:
            self.terminate()
            raise

    @staticmethod
    def _check(code, phase):
        if code:
            raise OSError(f"Windows 音频 {phase} 失败，代码 {code}")

    def _release(self, stopped=False):
        if self.returncode is not None:
            return
        if stopped:
            self._check(self.api.waveOutReset(self.handle), "reset")
        if self.prepared:
            self._check(self.api.waveOutUnprepareHeader(self.handle, ctypes.byref(self.header), ctypes.sizeof(self.header)), "unprepare")
            self.prepared = False
        self._check(self.api.waveOutClose(self.handle), "close")
        self.returncode = 0

    def poll(self):
        with self.lock:
            if self.returncode is None and self.header.flags & 1:  # WHDR_DONE
                self._release()
            return self.returncode

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("Windows waveOut", timeout)
            time.sleep(.01)
        return self.returncode

    def terminate(self):
        with self.lock:
            self._release(stopped=True)

    kill = terminate


def start_audio(path, percent):
    if sys.platform == "win32":
        return WindowsWavePlayback(path, percent)
    if sys.platform == "darwin":
        return subprocess.Popen(["/usr/bin/afplay", "-v", f"{percent / 100:.2f}", str(path)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    raise OSError("当前系统没有可用的原生音频实现。")


def start_notification(title, message):
    if sys.platform == "darwin":
        script = "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run"
        return subprocess.Popen(["/usr/bin/osascript", "-e", script, title[:200], message[:500]],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sys.platform != "win32":
        return None
    # Text is data passed through the environment, never inserted into code.
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Text = 'SJTU Course Watch'
    $icon.Visible = $true
    $icon.ShowBalloonTip(8000, $env:SJTU_NOTIFY_TITLE, $env:SJTU_NOTIFY_MESSAGE, [System.Windows.Forms.ToolTipIcon]::Info)
    $until = [DateTime]::UtcNow.AddSeconds(10)
    while ([DateTime]::UtcNow -lt $until) {
        [System.Windows.Forms.Application]::DoEvents()
        Start-Sleep -Milliseconds 100
    }
} finally { $icon.Visible = $false; $icon.Dispose() }
"""
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    return subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-STA", "-WindowStyle", "Hidden",
                             "-EncodedCommand", base64.b64encode(script.encode("utf-16le")).decode("ascii")],
                            env={**os.environ, "SJTU_NOTIFY_TITLE": title[:63], "SJTU_NOTIFY_MESSAGE": message[:255]},
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)


def show_launch_error(message, title="SJTU选课助手未启动"):
    show_windows_message(message, title, error=True)


def show_windows_message(message, title, *, error):
    if sys.platform == "win32":
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        user32.MessageBoxW(None, message, title, 0x10 if error else 0x40)
