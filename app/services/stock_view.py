"""종목 상세 화면에 필요한 데이터를 한 번에 모은다(읽기 전용, JSON으로 바로 바꿀 수 있는 dict).

돌려주는 구조:
  stock      : code, name, market, state(ready | available | unsupported)
  status     : now, base_date(마지막 확정 종가일), last_price_date(DB의 마지막 일봉), is_open(예측 구간이 열려 있는지),
               window(열린 구간), next_open_at(다음에 열리는 시각)
  candles    : 일봉 [{time, open, high, low, close, volume}] 오래된 순
  prediction : kind(current | pending | previous | none), readonly, 예측 값, components(요소별 기여도) 등
  history    : 최근 적중 기록과 요약(실제값이 채워진 예측만)
state가 ready가 아니면 candles(있으면)만 주고 prediction은 {"kind": "none"}이다.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from ..features.builder import FEATURE_COLUMNS
from ..features.common import latest_sigma
from ..model.weights import model_note
from ..model.predict import INTERCEPT, component_of, predict
from ..settings import Settings
from ..clock import to_naive_kst
from .calendar import TradingCalendar
from .prediction import select_prediction_to_show
from .refresh import _db
from .search import state_of

DEFAULT_DAYS = 250
HISTORY_LIMIT = 30
LABELS = {
    "ma7": "7일 이동평균", "ma14": "14일 이동평균", "ma30": "30일 이동평균", "ma120": "120일 이동평균",
    "market": "시장 지수(당일)", "market5": "시장 지수(5일)", "us": "미국 증시(직전 세션)", "volume": "거래량",
    INTERCEPT: "기본값",
}


def _num(x) -> float | None:
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) or math.isinf(x) else x


def _iso(d) -> str | None:
    if d is None:
        return None
    return d.isoformat(timespec="seconds") if isinstance(d, datetime) else d.isoformat()


def _window(w) -> dict | None:
    if w is None:
        return None
    return {"base_date": _iso(w.base_date), "target_date": _iso(w.target_date), "us_date": _iso(w.us_date),
            "start": _iso(w.start), "end": _iso(w.end)}


def candles_from_prices(prices, days: int) -> list[dict]:
    out = []
    for ts, row in prices.tail(days).iterrows():
        close = _num(row["close"])
        if close is None:
            continue
        o, h, l = (_num(row[c]) for c in ("open", "high", "low"))
        o, h, l = (close if v is None else v for v in (o, h, l))
        out.append({"time": ts.date().isoformat(), "open": o, "high": max(h, o, close), "low": min(l, o, close),
                    "close": close, "volume": _num(row["volume"]) or 0.0})
    return out


def _components(session, code: str, pred, prices, settings: Settings, db) -> tuple[list[dict] | None, float | None]:
    """저장된 점수와 모델 가중치로 요소별 기여도를 다시 계산한다. 점수가 없으면 (None, None)."""
    feats = db.get_features(session, code, start=pred.base_date, end=pred.base_date)
    weights = db.get_model_weights(session, pred.version)
    if len(feats) == 0 or not weights:
        return None, None
    row = feats.iloc[0]
    scores = {c: _num(row[c]) for c in FEATURE_COLUMNS}
    if any(v is None for v in scores.values()):
        return None, None
    import pandas as pd

    closes = prices["close"][prices.index <= pd.Timestamp(pred.base_date)]
    sigma = latest_sigma(closes, settings.scoring.sigma_window)
    try:
        res = predict(scores, weights, sigma, float(pred.base_close))
    except ValueError:
        return None, None
    items = []
    for c in FEATURE_COLUMNS:
        name = component_of(c)
        items.append({"name": name, "label": LABELS[name], "score": scores[c], "weight": float(weights[name]),
                      "contribution": res.contributions[name]})
    items.append({"name": INTERCEPT, "label": LABELS[INTERCEPT], "score": None,
                  "weight": float(weights.get(INTERCEPT, 0.0)), "contribution": res.contributions[INTERCEPT]})
    return items, _num(res.sigma60)


def _prediction_block(session, code, shown, prices, settings, db) -> dict:
    p = shown.prediction
    if shown.kind == "none" or p is None:
        return {"kind": "none", "readonly": True}
    components, sigma = _components(session, code, p, prices, settings, db)
    return {
        "kind": shown.kind, "readonly": shown.readonly, "version": p.version, "model_note": model_note(p.version),
        "base_date": _iso(p.base_date), "target_date": _iso(p.target_date), "base_close": _num(p.base_close),
        "pred_return_pct": _num(p.pred_return_pct), "up_prob": _num(p.up_prob),
        "price_low": _num(p.price_low), "price_high": _num(p.price_high), "sigma60": sigma,
        "components": components,
        "actual_close": _num(p.actual_close), "actual_return_pct": _num(p.actual_return_pct),
        "hit": None if p.hit is None else bool(p.hit),
    }


def _history_block(session, code: str, version: str | None, limit: int, db) -> dict:
    rows = db.get_recent_hits(session, code, version=version, limit=limit) if version else []
    items = [{"base_date": _iso(r.base_date), "target_date": _iso(r.target_date), "version": r.version,
              "pred_return_pct": _num(r.pred_return_pct), "actual_return_pct": _num(r.actual_return_pct),
              "hit": None if r.hit is None else bool(r.hit)} for r in rows]
    hits = sum(1 for i in items if i["hit"])
    return {"items": items, "settled": len(items), "hits": hits,
            "hit_rate": (hits / len(items)) if items else None}


def get_stock_view(
    session: Any, code: str, calendar: TradingCalendar, now: datetime, settings: Settings,
    *, days: int = DEFAULT_DAYS, history_limit: int = HISTORY_LIMIT, db=None,
) -> dict | None:
    """없는 종목이면 None. 그 밖에는 위 구조의 dict."""
    db = _db(db)
    stock = db.get_stock(session, code)
    if stock is None:
        return None
    now = to_naive_kst(now)
    state = calendar.prediction_state(now)
    prices = db.get_prices(session, code) if stock.is_tracked else None
    has_prices = prices is not None and len(prices) > 0
    status = {
        "now": _iso(now), "base_date": _iso(calendar.latest_base_date(now)),
        "last_price_date": _iso(prices.index.max().date()) if has_prices else None,
        "is_open": state.is_open, "window": _window(state.open_window), "next_open_at": _iso(state.next_open_at),
    }
    view = {
        "stock": {"code": stock.code, "name": stock.name, "market": stock.market, "state": state_of(stock)},
        "status": status,
        "candles": candles_from_prices(prices, days) if has_prices else [],
        "prediction": {"kind": "none", "readonly": True},
        "history": {"items": [], "settled": 0, "hits": 0, "hit_rate": None},
    }
    if view["stock"]["state"] != "ready" or not has_prices:
        return view
    shown = select_prediction_to_show(session, code, calendar, now, db=db)
    view["prediction"] = _prediction_block(session, code, shown, prices, settings, db)
    model = db.get_active_model(session)
    view["history"] = _history_block(session, code, model.version if model else None, history_limit, db)
    return view
