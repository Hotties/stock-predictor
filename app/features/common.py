"""점수 계산 공통 도우미. 점수는 모두 -1(하락 신호) ~ +1(상승 신호)로 자른 값이다(설계 문서 4절).

모든 계산은 과거 데이터만 쓰는 이동 계산(rolling, shift, pct_change)이라서 기준일 D의 점수는 D 이후 데이터에 영향받지 않는다.
계산할 수 없는 경우(데이터 부족, 변동성 0 등)는 오류가 아니라 NaN으로 둔다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def clip_score(x):
    """-1 이상 +1 이하로 자른다. Series나 숫자 모두 쓸 수 있다."""
    if isinstance(x, (pd.Series, pd.DataFrame)):
        return x.clip(-1.0, 1.0)
    return max(-1.0, min(1.0, float(x)))


def calc_sigma(returns: pd.Series, window: int) -> pd.Series:
    """최근 window거래일 수익률의 표준편차(σ). 설계 문서의 σ60은 window = 60."""
    return returns.rolling(window).std()


def finalize(raw: pd.Series) -> pd.Series:
    """자르기 전 값을 점수로 바꾼다: 무한대(변동성 0으로 나눈 경우)는 NaN으로 두고 -1~+1로 자른다."""
    return clip_score(raw.replace([np.inf, -np.inf], np.nan))


def latest_sigma(close: pd.Series, window: int) -> float | None:
    """종가 시리즈의 마지막 날짜 기준 σ(최근 window거래일 수익률의 표준편차). 계산할 수 없으면 None."""
    sigma = calc_sigma(close.astype(float).pct_change(), window)
    if len(sigma) == 0 or pd.isna(sigma.iloc[-1]):
        return None
    return float(sigma.iloc[-1])
