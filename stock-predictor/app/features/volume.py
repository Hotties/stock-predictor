"""거래량 점수: volume_score = clip( 부호(r(D)) x ln( V(D) / V20 ) / ln(volume_ln_base) ).

V20 = D 직전 volume_avg_window거래일의 평균 거래량(D 제외). 오른 날의 거래량 급증은 +, 내린 날은 -다.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..settings import ScoringSettings
from .common import finalize


def calc_volume_scores(close: pd.Series, volume: pd.Series, params: ScoringSettings) -> pd.Series:
    r = close.astype(float).pct_change()
    volume = volume.astype(float)
    avg = volume.shift(1).rolling(params.volume_avg_window).mean()
    ratio = volume / avg
    ratio = ratio.where(ratio > 0)               # 거래량 0이거나 평균이 0이면 계산하지 않는다
    return finalize(np.sign(r) * np.log(ratio) / math.log(params.volume_ln_base)).rename("volume_score")
