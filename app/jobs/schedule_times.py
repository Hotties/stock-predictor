"""작업 스케줄러에 등록할 시각을 설정에서 계산해 출력한다(scripts/schedule_refresh.ps1이 부른다).

아침 실행 = 예측이 열리는 시각(prediction_open_time) + 10분  -> 그날의 예측을 만든다
저녁 실행 = 일봉 확정 시각(data_final_time) + 5분            -> 확정된 종가를 받고 실제값을 채운다

시각 규칙을 설정 한 곳에서만 정하기 위해, PowerShell 스크립트에 시각을 직접 쓰지 않고 이 값을 받아 쓴다.
출력은 ASCII 두 줄이다:  morning=07:10 / evening=20:15
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from ..settings import Settings, load_settings

MORNING_OFFSET = timedelta(minutes=10)
EVENING_OFFSET = timedelta(minutes=5)


def _shift(t: time, delta: timedelta) -> time:
    """시각에 간격을 더한다. 자정을 넘으면 같은 날로 되돌아가 버리므로 오류로 알린다."""
    base = datetime.combine(date(2000, 1, 1), t)
    moved = base + delta
    if moved.date() != base.date():
        raise ValueError(f"{t:%H:%M}에 {delta}를 더하면 다음 날이 됩니다. 설정 시각을 더 이르게 하세요")
    return moved.time()


def schedule_times(settings: Settings) -> tuple[time, time]:
    """(아침 실행 시각, 저녁 실행 시각)."""
    s = settings.schedule
    return _shift(s.prediction_open_time, MORNING_OFFSET), _shift(s.data_final_time, EVENING_OFFSET)


def main() -> int:
    morning, evening = schedule_times(load_settings())
    print(f"morning={morning:%H:%M}")
    print(f"evening={evening:%H:%M}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
