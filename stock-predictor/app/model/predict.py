"""예측 계산(순수 함수, DB를 읽지 않는다). 설계 문서 4절의 예측식.

  예상 등락률(%) = 절편 + Σ ( 가중치 x 점수 )                      가중치 단위: 점수 1.0당 %p
  상승 확률      = Φ( 예상 등락률 / (σ60 x 100) )                   Φ: 표준정규분포 누적확률
  가격 범위      = 기준일 종가 x ( 1 + 예상 등락률/100 ± σ60 )      ±1σ, 아래쪽은 0 이하로 내려가지 않게 자른다

점수가 하나라도 빠져 있으면(데이터 부족) 예측하지 않고 ValueError를 낸다. σ60을 모르면 예상 등락률만 계산하고 확률·범위는 비워 둔다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

from ..features.builder import FEATURE_COLUMNS

INTERCEPT = "intercept"


def component_of(score_column: str) -> str:
    """점수 컬럼 이름 -> 가중치 항목 이름 (ma7_score -> ma7)."""
    return score_column[: -len("_score")] if score_column.endswith("_score") else score_column


COMPONENTS = [component_of(c) for c in FEATURE_COLUMNS]


@dataclass(frozen=True)
class PredictionResult:
    pred_return_pct: float
    up_prob: float | None
    price_low: float | None
    price_high: float | None
    contributions: dict          # 항목 -> 기여(%p). 절편 포함. 합계가 예상 등락률이다(화면의 항목별 기여도)
    sigma60: float | None


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _is_missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def predict(
    scores: Mapping[str, float | None], weights: Mapping[str, float], sigma60: float | None, base_close: float
) -> PredictionResult:
    missing = [c for c in FEATURE_COLUMNS if _is_missing(scores.get(c))]
    if missing:
        raise ValueError(f"점수가 없어 예측할 수 없습니다: {missing}")
    no_weight = [c for c in COMPONENTS if c not in weights]
    if no_weight:
        raise ValueError(f"가중치가 없는 항목이 있습니다: {no_weight}")

    contributions = {component_of(c): float(weights[component_of(c)]) * float(scores[c]) for c in FEATURE_COLUMNS}
    contributions[INTERCEPT] = float(weights.get(INTERCEPT, 0.0))
    pred = sum(contributions.values())

    up_prob = price_low = price_high = None
    if sigma60 is not None and not math.isnan(sigma60) and sigma60 > 0:
        up_prob = normal_cdf(pred / (sigma60 * 100.0))
        price_low = max(0.0, base_close * (1.0 + pred / 100.0 - sigma60))
        price_high = base_close * (1.0 + pred / 100.0 + sigma60)
        sigma = float(sigma60)
    else:
        sigma = None
    return PredictionResult(pred, up_prob, price_low, price_high, contributions, sigma)
