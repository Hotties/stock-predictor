"""시장 지수 점수(종목이 속한 시장의 KOSPI 또는 KOSDAQ).

market_score  = clip( r_지수(D) / σ60_지수 / market_div )                 당일 등락률
market5_score = clip( R5_지수 / (σ60_지수 x √5) / market_div )            최근 5일 누적 수익률
"""
from __future__ import annotations

import math

import pandas as pd

from ..settings import ScoringSettings
from .common import calc_sigma, finalize


def calc_market_scores(index_close: pd.Series, params: ScoringSettings) -> pd.DataFrame:
    """지수 종가 시리즈로 날짜마다 market_score, market5_score를 계산한다."""
    close = index_close.astype(float)
    r = close.pct_change()
    sigma = calc_sigma(r, params.sigma_window)
    r5 = close.pct_change(5)
    return pd.DataFrame(
        {
            "market_score": finalize(r / sigma / params.market_div),
            "market5_score": finalize(r5 / (sigma * math.sqrt(5)) / params.market_div),
        },
        index=close.index,
    )
