"""이동평균 점수: ma(N)_score = clip( gap(N) / (σ60 x √N x ma_k) ),  gap(N) = (종가 - MA(N)) / MA(N)."""
from __future__ import annotations

import math

import pandas as pd

from ..settings import ScoringSettings
from .common import calc_sigma, finalize

MA_WINDOWS = (7, 14, 30, 120)


def calc_ma_scores(close: pd.Series, params: ScoringSettings) -> pd.DataFrame:
    """종가 시리즈(날짜 인덱스)로 날짜마다 ma7, ma14, ma30, ma120 점수를 계산한다. 컬럼: ma7_score ... ma120_score."""
    close = close.astype(float)
    sigma = calc_sigma(close.pct_change(), params.sigma_window)
    out = {}
    for n in MA_WINDOWS:
        ma = close.rolling(n).mean()
        gap = (close - ma) / ma
        out[f"ma{n}_score"] = finalize(gap / (sigma * math.sqrt(n) * params.ma_k))
    return pd.DataFrame(out, index=close.index)
