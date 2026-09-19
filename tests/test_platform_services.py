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
