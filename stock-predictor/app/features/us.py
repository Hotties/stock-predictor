"""미국 증시 점수: us_score = clip( r_S&P500 / σ60_S&P500 / us_div ).

기준일 D의 대상일 T에 대해 T보다 앞선(T 제외) 가장 최근 미국 거래일의 등락률을 쓴다.
예: 월요일 T는 직전 금요일 세션, 미국 휴장일 뒤에는 그 전 세션. 한국 장이 열리기 전에 이미 확정된 정보라 누수가 아니다.
"""
from __future__ import annotations

import pandas as pd

from ..settings import ScoringSettings
from .common import calc_sigma, finalize


def calc_us_scores(
    us_close: pd.Series, base_dates, target_dates, params: ScoringSettings
) -> pd.Series:
    """base_dates[i]의 us 점수를 계산한다. target_dates[i]는 그 날의 예측 대상일 T. 반환 인덱스는 base_dates."""
    close = us_close.astype(float)
    r = close.pct_change()
    z = finalize(r / calc_sigma(r, params.sigma_window) / params.us_div)
    right = pd.DataFrame({"U": pd.to_datetime(close.index), "z": z.values}).sort_values("U")
    base = pd.DatetimeIndex(pd.to_datetime(list(base_dates)))
    left = pd.DataFrame({"D": base, "T": pd.to_datetime(list(target_dates))}).sort_values("T")
    merged = pd.merge_asof(left, right, left_on="T", right_on="U", allow_exact_matches=False)  # U < T
    return pd.Series(merged["z"].values, index=pd.DatetimeIndex(merged["D"])).reindex(base)
