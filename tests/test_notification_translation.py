import threading
import unittest
from unittest.mock import patch

from sjtu_course_watch.server import NativeAlarm


class NotificationTranslationTests(unittest.TestCase):
    def test_acknowledgement_cancels_translation_that_finishes_later(self):
        alarm = NativeAlarm(no_audio=True)
        entered, release = threading.Event(), threading.Event()
        def translate(title, message):
            entered.set()
            release.wait(2)
            return 'Translated title', 'Translated message'
        alarm.notification_formatter = translate
        try:
            alarm.activate('标题', '内容')
            with patch('sjtu_course_watch.platform_services.start_notification') as notification:
                worker = threading.Thread(target=alarm._translated_notification,
                    args=('标题', '内容', alarm.notification_generation))
                worker.start()
                self.assertTrue(entered.wait(2))
                alarm.acknowledge()
                release.set()
                worker.join(2)
                self.assertFalse(worker.is_alive())
                notification.assert_not_called()
        finally:
            release.set()
            alarm.close()

    def test_formatted_notice_keeps_the_full_title_and_message(self):
        alarm = NativeAlarm(no_audio=True)
        alarm.notification_formatter = lambda title, message: ('Translated ' + title, 'Translated ' + message)
        try:
            alarm.activate('title', 'message')
            with patch('sjtu_course_watch.platform_services.start_notification') as notification:
                alarm._translated_notification('title', 'message', alarm.notification_generation)
                notification.assert_called_once_with('Translated title', 'Translated message')
        finally:
            alarm.close()
