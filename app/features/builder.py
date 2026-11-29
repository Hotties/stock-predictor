"""점수 8개를 한 행으로 모은다. features_daily 한 행에 해당한다.

입력은 모두 판다스 자료이고 DB를 읽지 않는다(순수 계산).
  prices        : 종목 일봉(날짜 인덱스, close·volume 컬럼)
  market_close  : 종목이 속한 시장 지수 종가(KOSPI 또는 KOSDAQ)
  us_close      : S&P500 종가
  targets       : 기준일 D -> 예측 대상일 T (인덱스 = D, 값 = T)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from ..settings import ScoringSettings
from .market import calc_market_scores
from .moving_average import calc_ma_scores
from .us import calc_us_scores
from .volume import calc_volume_scores

FEATURE_COLUMNS = [
    "ma7_score", "ma14_score", "ma30_score", "ma120_score",
    "market_score", "market5_score", "us_score", "volume_score",
]


def build_feature_frame(
    prices: pd.DataFrame, market_close: pd.Series, us_close: pd.Series, targets: pd.Series, params: ScoringSettings
) -> pd.DataFrame:
    """targets의 모든 기준일에 대해 점수 8개와 target_date를 계산한다. 계산할 수 없는 점수는 NaN."""
    close = prices["close"].astype(float)
    volume = prices["volume"].astype(float)
    frame = calc_ma_scores(close, params)
    frame = frame.join(calc_market_scores(market_close, params).reindex(close.index))
    frame["volume_score"] = calc_volume_scores(close, volume, params)

    base = pd.DatetimeIndex(pd.to_datetime(list(targets.index)))
    target_dates = pd.DatetimeIndex(pd.to_datetime(list(targets.values)))
    frame = frame.reindex(base)
    frame["us_score"] = calc_us_scores(us_close, base, target_dates, params).values
    frame["target_date"] = target_dates
    frame.index.name = "base_date"
    return frame[FEATURE_COLUMNS + ["target_date"]]


@dataclass(frozen=True)
class FeatureRow:
    base_date: date
    target_date: date
    scores: dict          # 점수 이름 -> 값(계산할 수 없으면 None)

    @property
    def missing(self) -> list[str]:
        return [k for k, v in self.scores.items() if v is None]

    @property
    def complete(self) -> bool:
        return not self.missing


def build_features(
    prices: pd.DataFrame, market_close: pd.Series, us_close: pd.Series,
    base_date: date, target_date: date, params: ScoringSettings,
) -> FeatureRow:
    """기준일 하나의 점수 묶음. 기준일 이후 데이터는 쓰지 않는다(방어적으로 잘라 낸다)."""
    d, t = pd.Timestamp(base_date), pd.Timestamp(target_date)
    prices = prices.loc[prices.index <= d]
    market_close = market_close.loc[market_close.index <= d]
    us_close = us_close.loc[us_close.index < t]            # 미국은 대상일보다 앞선 세션만
    targets = pd.Series([t], index=pd.DatetimeIndex([d]))
    row = build_feature_frame(prices, market_close, us_close, targets, params).iloc[0]
    scores = {c: (None if pd.isna(row[c]) else float(row[c])) for c in FEATURE_COLUMNS}
    return FeatureRow(base_date, target_date, scores)


def feature_row_frame(row: FeatureRow) -> pd.DataFrame:
    """FeatureRow를 features_daily에 저장할 수 있는 한 행짜리 프레임으로 바꾼다(없는 점수는 NaN)."""
    data = {c: [float("nan") if row.scores[c] is None else row.scores[c]] for c in FEATURE_COLUMNS}
    data["target_date"] = [pd.Timestamp(row.target_date)]
    return pd.DataFrame(data, index=pd.DatetimeIndex([pd.Timestamp(row.base_date)], name="base_date"))
