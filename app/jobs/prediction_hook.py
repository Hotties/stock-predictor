"""갱신 작업(run_refresh)의 종목별 훅: 실제값 채우기 -> 예측 생성 (파이프라인 B3의 마지막 단계).

종목 일봉을 갱신한 같은 트랜잭션 안에서 불린다.
  1) fill_actuals: 대상일 종가가 확정·적재된 지난 예측에 실제 수익률과 적중 여부를 채우고, 이미 채운 최근 예측은 일봉에 맞게 다시 확인한다.
  2) create_prediction: 예측 구간이 열려 있고 필요한 데이터가 다 있으면 이번 예측을 만든다.
구간 밖(closed)이나 이미 있는 예측(exists)은 정상이라 경고로 올리지 않고 건수만 센다.
데이터가 모자라 예측을 못 만든 경우(not_ready, insufficient)만 경고 문구를 돌려준다.
"""
from __future__ import annotations

from collections import Counter

from ..services.prediction import create_prediction, fill_actuals


class PredictionHook:
    def __init__(self) -> None:
        self.counts: Counter = Counter()      # 예측 결과 상태별 종목 수
        self.settled = 0                      # 실제값을 채운 예측 수
        self.revised = 0                      # 이미 채운 실제값을 일봉에 맞게 다시 계산한 예측 수
        self.waiting_actual = 0               # 확정 시각이 지났지만 일봉이 아직 없어 못 채운 예측 수

    def __call__(self, ctx, session, report) -> str | None:
        now = ctx.now()
        fill = fill_actuals(session, ctx.calendar, now, code=report.code, db=ctx.db)
        self.settled += fill.settled
        self.revised += fill.revised
        self.waiting_actual += fill.pending
        out = create_prediction(session, report.code, ctx.calendar, now, ctx.settings, db=ctx.db)
        self.counts[out.status] += 1
        if out.status == "not_ready":
            return f"예측 보류: {out.reason}"
        if out.status == "insufficient":
            return f"예측 보류: 계산하지 못한 점수 {', '.join(out.missing)}"
        return None

    def summary(self) -> str:
        order = ["created", "exists", "closed", "not_ready", "insufficient", "unsupported"]
        names = {"created": "새 예측", "exists": "이미 있음", "closed": "구간 밖", "not_ready": "데이터 부족",
                 "insufficient": "점수 부족", "unsupported": "지원 안 함"}
        parts = [f"{names[k]} {self.counts[k]}" for k in order if self.counts[k]]
        parts.append(f"실제값 채움 {self.settled}")
        if self.revised:
            parts.append(f"실제값 고침 {self.revised}")
        if self.waiting_actual:
            parts.append(f"실제값 대기 {self.waiting_actual}")
        return ", ".join(parts)
