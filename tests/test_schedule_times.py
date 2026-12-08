"""스케줄러 시각 계산 테스트: 설정 값에서 아침·저녁 실행 시각이 나온다."""
import unittest
from dataclasses import replace
from datetime import time

from app.jobs.schedule_times import schedule_times
from app.settings import ScheduleSettings, Settings


def with_times(**kw):
    return replace(Settings(), schedule=ScheduleSettings(**kw))


class ScheduleTimesTest(unittest.TestCase):
    def test_defaults_give_0710_and_2015(self):
        self.assertEqual(schedule_times(Settings()), (time(7, 10), time(20, 15)))

    def test_follows_settings(self):
        s = with_times(data_final_time=time(21, 0), prediction_open_time=time(6, 30))
        self.assertEqual(schedule_times(s), (time(6, 40), time(21, 5)))

    def test_crossing_midnight_is_an_error(self):
        with self.assertRaises(ValueError):
            schedule_times(with_times(data_final_time=time(23, 58)))


if __name__ == "__main__":
    unittest.main()
