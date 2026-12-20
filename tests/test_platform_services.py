"""Silent native backend regression with synthetic PCM and fake device calls."""
import ctypes
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from sjtu_course_watch.platform_services import WaveHeader, WindowsWavePlayback, pcm_volume, start_notification
from sjtu_course_watch.server import NativeAlarm


class WindowsAudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "中文 空格.wav"
        with wave.open(str(self.path), "wb") as out:
            out.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            out.writeframes(struct.pack("<hhh", -32768, 0, 32767))
        self.api = Mock()
        for name in ("Open", "PrepareHeader", "Write", "Reset", "UnprepareHeader", "Close"):
            getattr(self.api, "waveOut" + name).return_value = 0

    def test_truncated_or_invalid_audio_is_rejected_before_device_open(self):
        valid = self.path.read_bytes()
        for data in (b"", b"not a wave file", valid[:-1], valid[:-4]):
            with self.subTest(size=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(OSError):
                    WindowsWavePlayback(self.path, 85, self.api)
        self.api.waveOutOpen.assert_not_called()

    def test_driver_cleanup_error_cannot_break_status_or_acknowledgement(self):
        with patch("sjtu_course_watch.server.threading.Thread"):
            alarm = NativeAlarm()
        playback = WindowsWavePlayback(self.path, 50, self.api)
        alarm.audio_process = playback
        alarm.resume()
        playback.header.flags |= 1
        self.api.waveOutClose.side_effect = [5, 5, 0]
        status = alarm.status()
        self.assertFalse(status["sounding"])
        self.assertTrue(status["soundError"])
        alarm.acknowledge()
        self.assertFalse(alarm.active.is_set())
        alarm.close()
        self.assertEqual(playback.returncode, 0)
        self.api.waveOutUnprepareHeader.assert_called_once()

    def test_damaged_sound_does_not_kill_the_alarm_loop(self):
        self.path.write_bytes(b"bad")
        with patch("sjtu_course_watch.server.threading.Thread"):
            alarm = NativeAlarm(sound_path=self.path)
        alarm.resume()
        with patch("sjtu_course_watch.server.sys.platform", "win32"), patch.object(
                alarm.closed, "wait", side_effect=lambda _: alarm.closed.set()):
            alarm._loop()
        self.assertTrue(alarm.status()["soundError"])
        alarm.close()

    def test_volume_is_pcm_only_and_preserves_length(self):
        data = struct.pack("<hhh", -32768, 0, 32767)
        self.assertEqual(pcm_volume(data, 100), data)
        self.assertEqual(pcm_volume(data, 0), b"\0" * 6)
        self.assertEqual(struct.unpack("<hhh", pcm_volume(data, 50)), (-16384, 0, 16384))

    def test_stop_resets_and_releases_once(self):
        playback = WindowsWavePlayback(self.path, 50, self.api)
        self.assertIsNone(playback.poll())
        playback.terminate()
        playback.terminate()
        self.assertEqual(playback.wait(.1), 0)
        self.api.waveOutReset.assert_called_once()
        self.api.waveOutUnprepareHeader.assert_called_once()
        self.api.waveOutClose.assert_called_once()

    def test_completed_buffer_released_without_reset(self):
        playback = WindowsWavePlayback(self.path, 50, self.api)
        playback.header.flags |= 1
        self.assertEqual(playback.wait(.1), 0)
        self.api.waveOutReset.assert_not_called()
        self.api.waveOutClose.assert_called_once()

    def test_write_failure_releases_device(self):
        self.api.waveOutWrite.return_value = 5
        with self.assertRaisesRegex(OSError, "write.*5"):
            WindowsWavePlayback(self.path, 85, self.api)
        self.api.waveOutReset.assert_called_once()
        self.api.waveOutClose.assert_called_once()

    def test_pointer_sized_header(self):
        self.assertEqual(ctypes.sizeof(WaveHeader), 48 if ctypes.sizeof(ctypes.c_void_p) == 8 else 32)

    def test_windows_notification_treats_text_as_data(self):
        with patch("sjtu_course_watch.platform_services.sys.platform", "win32"), patch("sjtu_course_watch.platform_services.subprocess.Popen") as spawn, \
             patch("sjtu_course_watch.platform_services.subprocess.CREATE_NO_WINDOW", 0x08000000, create=True):
            title = "literal $(do-not-execute) ' 中文"
            start_notification(title, "message")
            self.assertEqual(spawn.call_args.kwargs["env"]["SJTU_NOTIFY_TITLE"], title)
            self.assertNotIn(title, " ".join(spawn.call_args.args[0]))
            self.assertIn("Hidden", spawn.call_args.args[0])

    def test_no_audio_tests_do_not_spawn_notification(self):
        with patch("sjtu_course_watch.server.threading.Thread"), patch("sjtu_course_watch.platform_services.start_notification") as notify:
            alarm = NativeAlarm(no_audio=True)
            alarm.activate("test", "test")
            notify.assert_not_called()
            alarm.close()

    def test_confirmation_stops_owned_notification(self):
        with patch("sjtu_course_watch.server.threading.Thread"):
            alarm = NativeAlarm()
        process = Mock()
        process.poll.return_value = None
        alarm.notification_process = process
        alarm.acknowledge()
        process.terminate.assert_called_once()
        self.assertIsNone(alarm.notification_process)
        alarm.close()

    def test_alarm_mute_repeat_and_ack_with_windows_playback(self):
        with patch("sjtu_course_watch.server.threading.Thread"):
            alarm = NativeAlarm(sound_path=self.path)
        alarm.set_settings({"volumePercent": 45, "muted": True, "repeatCount": 2, "systemNotification": False})
        self.assertEqual(alarm._effective_volume(), 0)
        alarm.resume()
        self.assertEqual(alarm.status()["sounding"], False)
        alarm.set_settings({"volumePercent": 60, "muted": False, "repeatCount": 2, "systemNotification": False})
        self.assertEqual(alarm._effective_volume(), 60)
        playback = WindowsWavePlayback(self.path, alarm._effective_volume(), self.api)
        alarm.audio_process = playback
        alarm.resume()
        self.assertTrue(alarm.status()["sounding"])
        alarm.acknowledge()
        self.assertFalse(alarm.active.is_set())
        self.assertFalse(alarm.status()["sounding"])
        self.assertEqual(playback.returncode, 0)
        self.api.waveOutReset.assert_called_once()
        self.api.waveOutUnprepareHeader.assert_called_once()
        self.api.waveOutClose.assert_called_once()
        alarm.close()

    def test_windows_cookie_detection_and_titlebar_theme_helper(self):
        import importlib.util
        if importlib.util.find_spec("PySide6") is None:
            self.skipTest("PySide6 not installed")
        from sjtu_course_watch.desktop import _apply_windows_titlebar_theme, _school_cookie_file_exists

        with tempfile.TemporaryDirectory() as root:
            runtime = Path(root)
            self.assertFalse(_school_cookie_file_exists(None))
            self.assertFalse(_school_cookie_file_exists(runtime))
            legacy = runtime / "webview/school/Cookies"
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(b"sqlite")
            self.assertTrue(_school_cookie_file_exists(runtime))
            legacy.unlink()
            self.assertFalse(_school_cookie_file_exists(runtime))
            nested = runtime / "webview/school/Network/Cookies"
            nested.parent.mkdir(parents=True)
            nested.write_bytes(b"sqlite")
            self.assertTrue(_school_cookie_file_exists(runtime))

        class BadWindow:
            def winId(self):
                raise ValueError("no handle")

        self.assertFalse(_apply_windows_titlebar_theme(BadWindow(), True))
        with patch("sjtu_course_watch.desktop.sys.platform", "darwin"):
            self.assertFalse(_apply_windows_titlebar_theme(BadWindow(), True))
