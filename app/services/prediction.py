"""예측 생성, 실제값 채우기, 화면에 보여 줄 예측 고르기 (설계 문서 4절·10-2절).

예측 가능 구간(TradingCalendar.prediction_window)에서만 새 예측을 만든다. 구간 밖(대기 구간)에는 만들지 않고 마지막 예측을 읽기 전용으로 보여 준다.
구간 안이라도 필요한 데이터(종목·시장 지수 일봉, 확정된 미국 종가)가 아직 없으면 만들지 않고 이유를 알려 준다.
다음 갱신에서 데이터가 들어오면 같은 함수가 다시 호출되어 예측이 만들어진다(구간이 끝나기 전까지).
DB 함수는 db 인자(기본: app.db.repo)로 받는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from ..features.builder import build_features, feature_row_frame
from ..features.common import latest_sigma
from ..model.predict import PredictionResult, predict
from ..model.weights import SHADOW_VERSIONS, ensure_v0_model
from ..settings import Settings
from .calendar import PredictionState, PredictionWindow, TradingCalendar, _naive_kst
from .refresh import _db

US_SYMBOL = "US500"


# ------------------------------------------------------------------ 예측 생성
@dataclass
class PredictionOutcome:
    status: str                          # created | exists | closed | unsupported | not_ready | insufficient
    code: str
    window: PredictionWindow | None = None          # 예측 대상 구간(구간 밖이면 None)
    prediction: PredictionResult | None = None      # created일 때만
    version: str | None = None
    reason: str = ""                                # not_ready·insufficient·unsupported 사유(화면·로그용)
    missing: list[str] = field(default_factory=list)  # insufficient일 때 계산하지 못한 점수
    next_open_at: datetime | None = None            # closed일 때 다음에 열리는 시각


def _last_date(df: pd.DataFrame) -> date | None:
    return None if df is None or len(df) == 0 else pd.Timestamp(df.index.max()).date()


def create_prediction(
    session: Any, code: str, calendar: TradingCalendar, now: datetime, settings: Settings, *, db=None
) -> PredictionOutcome:
    db = _db(db)
    state: PredictionState = calendar.prediction_state(now)
    if not state.is_open:
        return PredictionOutcome("closed", code, next_open_at=state.next_open_at,
                                 reason="예측 가능 구간이 아닙니다(미국 마감 후 07:00 ~ 대상일 장 마감 16:30)")
    w = state.open_window
    stock = db.get_stock(session, code)
    if stock is None or not stock.is_active:
        return PredictionOutcome("unsupported", code, w, reason="지원 대상이 아닌 종목입니다")

    ensure_v0_model(session, db=db)
    model = db.get_active_model(session)
    existing = db.get_prediction(session, code, w.base_date, model.version)
    if existing is not None:
        return PredictionOutcome("exists", code, w, version=model.version)

    # 필요한 데이터가 다 들어왔는지 확인한다(없으면 학습 때와 다른 값으로 예측하게 되므로 만들지 않는다)
    prices = db.get_prices(session, code, end=w.base_date)
    market = db.get_index(session, stock.market, end=w.base_date)
    us = db.get_index(session, US_SYMBOL, end=w.us_date)
    if _last_date(prices) is None or _last_date(prices) < w.base_date:
        return PredictionOutcome("not_ready", code, w, reason=f"기준일({w.base_date}) 일봉이 아직 없습니다")
    if _last_date(market) is None or _last_date(market) < w.base_date:
        return PredictionOutcome("not_ready", code, w, reason=f"{stock.market} 지수의 기준일({w.base_date}) 종가가 아직 없습니다")
    if _last_date(us) is None or _last_date(us) < w.us_date:
        return PredictionOutcome("not_ready", code, w, reason=f"미국 지수의 {w.us_date} 종가가 아직 없습니다")

    row = build_features(prices, market["close"], us["close"], w.base_date, w.target_date, settings.scoring)
    if not row.complete:
        return PredictionOutcome("insufficient", code, w, reason=f"계산하지 못한 점수가 있습니다: {row.missing}", missing=row.missing)

    base_close = float(prices["close"].iloc[-1])
    sigma = latest_sigma(prices["close"], settings.scoring.sigma_window)
    result = predict(row.scores, model.weights, sigma, base_close)

    db.upsert_features(session, code, feature_row_frame(row))
    db.upsert_prediction(session, {
        "code": code, "base_date": w.base_date, "target_date": w.target_date, "version": model.version,
        "base_close": base_close, "pred_return_pct": result.pred_return_pct, "up_prob": result.up_prob,
        "price_low": result.price_low, "price_high": result.price_high,
    })
    # shadow: 활성 모델이 아닌 비교용 모델(v0)의 예측도 같은 점수로 함께 저장한다(화면에는 활성 모델만 보인다)
    for version in SHADOW_VERSIONS:
        if version == model.version:
            continue
        weights = db.get_model_weights(session, version)
        if not weights:
            continue
        shadow = predict(row.scores, weights, sigma, base_close)
        db.upsert_prediction(session, {
            "code": code, "base_date": w.base_date, "target_date": w.target_date, "version": version,
            "base_close": base_close, "pred_return_pct": shadow.pred_return_pct, "up_prob": shadow.up_prob,
            "price_low": shadow.price_low, "price_high": shadow.price_high,
        })
    return PredictionOutcome("created", code, w, result, model.version)


# ------------------------------------------------------------------ 실제값 채우기
RESETTLE_LOOKBACK_DAYS = 10    # 이미 채운 실제값을 다시 확인하는 기간(달력일). 일봉이 하루 이틀 뒤에 고쳐지는 경우를 덮는다

@dataclass
class FillReport:
    settled: int = 0      # 실제값을 채운 예측 수
    pending: int = 0      # 대상일 종가가 DB에 아직 없어 못 채운 예측 수
    revised: int = 0      # 이미 채운 실제값이 지금 일봉과 달라 다시 계산한 예측 수


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def fill_actuals(
    session: Any, calendar: TradingCalendar, now: datetime, *, code: str | None = None, db=None
) -> FillReport:
    """대상일 종가가 확정된 예측에 실제 종가, 실제 등락률, 방향 적중 여부를 기록한다.

    실제 등락률은 DB의 일봉으로 계산한다(예측을 저장한 뒤 수정주가가 바뀌어도 두 종가가 같은 기준이 되도록).
    방향 적중은 예상 등락률과 실제 등락률의 부호가 같을 때다(둘 다 0이면 적중).
    이미 채운 최근 예측도 매번 다시 계산해, 일봉이 나중에 고쳐졌으면 실제값을 바로잡는다(revised).
    """
    db = _db(db)
    confirmed = calendar.latest_base_date(now)                      # 마지막 확정 종가일
    rep = FillReport()
    for p in db.get_unsettled_predictions(session, target_up_to=confirmed, code=code):
        values = _settled_values(session, db, p)
        if values is None:
            rep.pending += 1
            continue
        db.set_prediction_actual(session, p.id, *values)
        rep.settled += 1
    # 일봉은 나중에 고쳐질 수 있다(확정 전 종가로 이미 채운 경우). 최근 예측만 다시 계산해 달라진 것을 고친다.
    for p in db.get_settled_predictions(session, since_target=confirmed - timedelta(days=RESETTLE_LOOKBACK_DAYS), code=code):
        values = _settled_values(session, db, p)
        if values is not None and _differs(p, values):
            db.set_prediction_actual(session, p.id, *values)
            rep.revised += 1
    return rep


def _settled_values(session: Any, db, p) -> tuple[float, float, bool] | None:
    """DB의 일봉으로 (실제 종가, 실제 등락률, 적중)을 계산한다. 대상일 종가가 없으면 None."""
    actual = db.get_close_on(session, p.code, p.target_date)
    if actual is None:
        return None
    base = db.get_close_on(session, p.code, p.base_date) or p.base_close
    actual_pct = (float(actual) / float(base) - 1.0) * 100.0
    return float(actual), actual_pct, _sign(p.pred_return_pct) == _sign(actual_pct)


def _differs(p, values: tuple[float, float, bool]) -> bool:
    """저장된 실제값이 새로 계산한 값과 다른가. 반올림 오차(0.01원, 0.01%, 등락률 0.0005)는 무시한다."""
    actual, pct, hit = values
    stored = float(p.actual_close)
    if abs(actual - stored) > max(0.01, abs(stored) * 1e-4):
        return True
    if p.actual_return_pct is None or abs(pct - float(p.actual_return_pct)) > 0.0005:
        return True
    return bool(p.hit) != bool(hit)


# ------------------------------------------------------------------ 화면에 보여 줄 예측
@dataclass
class ShownPrediction:
    kind: str                              # current | pending | previous | none
    prediction: Any = None                 # DB의 예측 행(없으면 None)
    window: PredictionWindow | None = None  # 그 예측의 구간(기준일·대상일)
    state: PredictionState | None = None

    @property
    def readonly(self) -> bool:
        """current가 아니면 화면의 예측 영역은 비활성화하고 읽기만 한다."""
        return self.kind != "current"


def select_prediction_to_show(
    session: Any, code: str, calendar: TradingCalendar, now: datetime, *, db=None
) -> ShownPrediction:
    """지금 시각에 화면이 보여 줄 예측을 고른다(읽기만 한다).

    current : 구간이 열려 있고 이 구간의 예측이 있음
    pending : 구간이 열려 있는데 예측이 아직 없음(만드는 중). 가장 최근에 끝난 구간의 예측을 읽기 전용으로 함께 준다
    previous: 대기 구간. 가장 최근에 끝난 구간의 예측을 읽기 전용으로 준다
    none    : 보여 줄 예측이 없음(활성 모델이 없거나 지금까지 만든 예측이 없음)
    """
    db = _db(db)
    state = calendar.prediction_state(now)
    model = db.get_active_model(session)
    if model is None:
        return ShownPrediction("none", state=state)
    last = state.last_window
    if state.is_open:
        w = state.open_window
        pred = db.get_prediction_for_target(session, code, w.target_date, model.version)
        if pred is not None:
            return ShownPrediction("current", pred, w, state)
        prev = db.get_prediction_for_target(session, code, last.target_date, model.version) if last else None
        return ShownPrediction("pending", prev, last if prev is not None else None, state)
    prev = db.get_prediction_for_target(session, code, last.target_date, model.version) if last else None
    if prev is None:
        return ShownPrediction("none", state=state)
    return ShownPrediction("previous", prev, last, state)
