"""학습·검증용 표(패널)를 만든다: 종목 x 기준일마다 점수 8개와 정답(다음 거래일 수익률).

각 행 = 기준일 D에 종목 하나.
  점수 8개  : 운영(예측 생성)과 같은 build_feature_frame으로 계산한다(기준일 이후 데이터는 쓰지 않는다).
  ret_pct   : 정답. 다음 거래일 T의 종가 / D의 종가 - 1 (%)
  prev_ret_pct : D의 등락률(%) -- 기준선 "어제와 동일"에 쓴다
점수를 하나라도 계산할 수 없거나(이력 부족), 다음 거래일 일봉이 없는 행은 뺀다(가장 최근 기준일은 정답이 없어서 빠진다).
순수 계산이며 DB는 load_panel에서만 읽는다.
"""
from __future__ import annotations

from datetime import date
from typing import Callable

import pandas as pd

from ..features.builder import FEATURE_COLUMNS, build_feature_frame
from ..settings import ScoringSettings

LABEL_COLUMNS = ["ret_pct", "prev_ret_pct"]
PANEL_COLUMNS = ["code", "base_date", "target_date", *FEATURE_COLUMNS, *LABEL_COLUMNS]


def _empty() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="object" if c == "code" else "float64") for c in PANEL_COLUMNS})


def memoized(next_day: Callable[[date], date | None]) -> Callable[[date], date | None]:
    """다음 거래일 함수의 결과를 기억해 둔다(종목마다 같은 날짜를 다시 묻지 않게). 달력 범위를 벗어나면 None."""
    cache: dict = {}

    def wrapped(d: date):
        if d not in cache:
            try:
                cache[d] = next_day(d)
            except Exception:  # noqa: BLE001  (달력 범위를 벗어난 날짜)
                cache[d] = None
        return cache[d]

    return wrapped


def build_stock_panel(
    code: str, prices: pd.DataFrame, market_close: pd.Series, us_close: pd.Series,
    next_day: Callable[[date], date | None], params: ScoringSettings,
) -> pd.DataFrame:
    if prices is None or len(prices) == 0:
        return _empty()
    close = prices["close"].astype(float)
    have = set(close.index)
    pairs = []
    for d in close.index:
        t = next_day(d.date())
        if t is not None and pd.Timestamp(t) in have:
            pairs.append((d, pd.Timestamp(t)))
    if not pairs:
        return _empty()
    targets = pd.Series([t for _, t in pairs], index=pd.DatetimeIndex([d for d, _ in pairs]))
    frame = build_feature_frame(prices, market_close, us_close, targets, params)
    base_close = close.reindex(frame.index).to_numpy()
    target_close = close.reindex(pd.DatetimeIndex(frame["target_date"])).to_numpy()
    out = frame.copy()
    out["ret_pct"] = (target_close / base_close - 1.0) * 100.0
    out["prev_ret_pct"] = (close.pct_change() * 100.0).reindex(frame.index).to_numpy()
    out.insert(0, "code", code)
    out = out.reset_index().rename(columns={"index": "base_date"})
    out = out.dropna(subset=FEATURE_COLUMNS + ["ret_pct", "prev_ret_pct"])
    return out[PANEL_COLUMNS].reset_index(drop=True)


def build_panel(
    prices_by_code: dict, market_close_by_code: dict, us_close: pd.Series,
    next_day: Callable[[date], date | None], params: ScoringSettings,
) -> pd.DataFrame:
    """종목별 표를 합친다. market_close_by_code[code] = 그 종목이 속한 시장 지수 종가."""
    nd = memoized(next_day)
    parts = [build_stock_panel(c, p, market_close_by_code[c], us_close, nd, params) for c, p in prices_by_code.items()]
    parts = [p for p in parts if len(p)]
    if not parts:
        return _empty()
    panel = pd.concat(parts, ignore_index=True)
    return panel.sort_values(["base_date", "code"]).reset_index(drop=True)


def load_panel(session, calendar, settings, *, db=None, codes=None) -> pd.DataFrame:
    """DB의 편입·지원 종목(또는 codes)으로 표를 만든다."""
    from ..services.refresh import _db

    db = _db(db)
    stocks = [s for s in db.list_stocks(session, is_tracked=True, is_active=True) if codes is None or s.code in codes]
    markets = {m: db.get_index(session, m)["close"] for m in {s.market for s in stocks}}
    us = db.get_index(session, "US500")["close"]
    prices = {s.code: db.get_prices(session, s.code) for s in stocks}
    market_of = {s.code: markets[s.market] for s in stocks}
    return build_panel(prices, market_of, us, calendar.next_trading_day, settings.scoring)
