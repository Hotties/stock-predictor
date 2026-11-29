"""점수 계산 테스트(순수 계산, DB·네트워크 없음).

- 설계 문서 4절 산식을 손으로 계산한 값과 비교한다.
- M0 점검 스크립트(scripts/m0_score_distribution.py)와 같은 값이 나오는지 대조한다.
- 기준일 이후 데이터를 바꿔도 기준일의 점수가 변하지 않는지(누수 테스트) 확인한다.
달력은 test_calendar의 가짜 달력(한국 휴장 2026-10-09, 미국 휴장 2026-11-04(수))이다.
"""
import importlib.util
import math
import unittest
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.features.builder import FEATURE_COLUMNS, build_feature_frame, build_features
from app.features.common import clip_score, finalize
from app.features.market import calc_market_scores
from app.features.moving_average import calc_ma_scores
from app.features.us import calc_us_scores
from app.features.volume import calc_volume_scores
from app.settings import PROJECT_ROOT, ScoringSettings
from tests.backends import kr_days
from tests.test_calendar import make

PARAMS = ScoringSettings()          # 확정 상수: ma_k 1.5, market_div 2.7, us_div 2.5, volume_ln_base 4, σ60, 거래량 20일
CAL = make()
START, END = date(2025, 1, 2), date(2026, 11, 4)
KR = kr_days(CAL, START, END)
D_IDX = pd.DatetimeIndex([pd.Timestamp(d) for d in KR])
US_DAYS = [d for d in (START + timedelta(days=i) for i in range((END - START).days + 3))
           if d.weekday() < 5 and d != date(2026, 11, 4)]     # 미국 휴장 11/4
U_IDX = pd.DatetimeIndex([pd.Timestamp(d) for d in US_DAYS])


def walk(idx, vol=0.02, base=100.0, seed=0):
    rng = np.random.default_rng(seed)
    return pd.Series(base * np.cumprod(1 + rng.normal(0, vol, len(idx))), index=idx)


def make_data():
    close = walk(D_IDX, 0.02, 100.0, seed=1)
    rng = np.random.default_rng(2)
    volume = pd.Series(rng.integers(1000, 9000, len(D_IDX)).astype(float), index=D_IDX)
    market = walk(D_IDX, 0.01, 2500.0, seed=3)
    us = walk(U_IDX, 0.01, 5000.0, seed=4)
    return close, volume, market, us


def targets_for(base_dates):
    return pd.Series([pd.Timestamp(CAL.next_trading_day(d)) for d in base_dates], index=pd.DatetimeIndex([pd.Timestamp(d) for d in base_dates]))


class ScoreFormulaTest(unittest.TestCase):
    def setUp(self):
        self.close, self.volume, self.market, self.us = make_data()
        self.i = 300                                          # 점검할 날짜 위치
        self.d = self.close.index[self.i]

    def test_clip_and_finalize(self):
        self.assertEqual(clip_score(5.0), 1.0)
        self.assertEqual(clip_score(-5.0), -1.0)
        self.assertEqual(clip_score(0.3), 0.3)
        out = finalize(pd.Series([2.0, -3.0, 0.5, np.inf, -np.inf, np.nan]))
        self.assertEqual(out.iloc[:3].tolist(), [1.0, -1.0, 0.5])
        self.assertTrue(out.iloc[3:].isna().all())            # 무한대·NaN은 NaN으로 둔다

    def test_ma_scores_match_manual_formula(self):
        scores = calc_ma_scores(self.close, PARAMS)
        r = self.close.pct_change()
        sigma = r.rolling(60).std()
        for n in (7, 14, 30, 120):
            ma = self.close.rolling(n).mean()
            expected = ((self.close - ma) / ma / (sigma * math.sqrt(n) * 1.5)).clip(-1, 1)
            self.assertAlmostEqual(scores[f"ma{n}_score"].iloc[self.i], expected.iloc[self.i], places=12)
        self.assertEqual(list(scores.columns), ["ma7_score", "ma14_score", "ma30_score", "ma120_score"])

    def test_market_scores_match_manual_formula(self):
        scores = calc_market_scores(self.market, PARAMS)
        r = self.market.pct_change()
        sigma = r.rolling(60).std()
        d1 = r.iloc[self.i] / sigma.iloc[self.i] / 2.7
        d5 = (self.market.iloc[self.i] / self.market.iloc[self.i - 5] - 1) / (sigma.iloc[self.i] * math.sqrt(5)) / 2.7
        self.assertAlmostEqual(scores["market_score"].iloc[self.i], max(-1, min(1, d1)), places=12)
        self.assertAlmostEqual(scores["market5_score"].iloc[self.i], max(-1, min(1, d5)), places=12)

    def test_volume_score_uses_previous_20_days_excluding_today(self):
        scores = calc_volume_scores(self.close, self.volume, PARAMS)
        avg20 = self.volume.iloc[self.i - 20:self.i].mean()          # 오늘(i)은 제외
        r = self.close.iloc[self.i] / self.close.iloc[self.i - 1] - 1
        expected = np.sign(r) * math.log(self.volume.iloc[self.i] / avg20) / math.log(4)
        self.assertAlmostEqual(scores.iloc[self.i], max(-1, min(1, expected)), places=12)

    def test_volume_direction_sign(self):
        # 같은 거래량 급증이라도 오른 날은 +, 내린 날은 -
        close = pd.Series(np.linspace(100, 110, 60), index=pd.bdate_range("2026-01-01", periods=60))
        vol = pd.Series(1000.0, index=close.index)
        vol.iloc[-1] = 4000.0                                          # 평균의 4배
        up = calc_volume_scores(close, vol, PARAMS).iloc[-1]
        down = calc_volume_scores(close.iloc[:-1].append(pd.Series([90.0], index=[close.index[-1]])) if hasattr(close, "append") else
                                  pd.concat([close.iloc[:-1], pd.Series([90.0], index=[close.index[-1]])]), vol, PARAMS).iloc[-1]
        self.assertAlmostEqual(up, 1.0, places=12)                     # ln 4 / ln 4 = 1
        self.assertAlmostEqual(down, -1.0, places=12)

    def test_us_scores_follow_the_latest_session_before_target(self):
        base = [date(2026, 10, 30), date(2026, 11, 3), date(2026, 11, 4)]     # 금, 화, 수
        tg = targets_for(base)
        got = calc_us_scores(self.us, tg.index, tg.values, PARAMS)
        r = self.us.pct_change()
        z = (r / r.rolling(60).std() / 2.5).clip(-1, 1)
        for d in base:
            t = CAL.next_trading_day(d)
            u = pd.Timestamp(CAL.latest_us_session_before(t))
            self.assertAlmostEqual(got[pd.Timestamp(d)], z[u], places=12, msg=f"{d} -> T={t}, U={u.date()}")
        # 금요일 -> 월요일 대상은 금요일 세션, 수요일 -> 목요일 대상은 (수 휴장이라) 화요일 세션
        self.assertEqual(CAL.latest_us_session_before(CAL.next_trading_day(date(2026, 10, 30))), date(2026, 10, 30))
        self.assertEqual(CAL.latest_us_session_before(CAL.next_trading_day(date(2026, 11, 4))), date(2026, 11, 3))

    def test_all_scores_stay_within_bounds(self):
        targets = targets_for(KR[:-1])
        frame = build_feature_frame(pd.DataFrame({"close": self.close, "volume": self.volume}), self.market, self.us, targets, PARAMS)
        values = frame[FEATURE_COLUMNS]
        self.assertLessEqual(np.nanmax(values.values), 1.0)
        self.assertGreaterEqual(np.nanmin(values.values), -1.0)

    def test_extreme_move_is_clipped_to_one(self):
        idx = pd.bdate_range("2025-01-01", periods=200)
        close = pd.Series(100.0 + np.sin(np.arange(200)) * 0.5, index=idx)
        close.iloc[-1] = 180.0                                           # 갑작스러운 80% 상승
        scores = calc_ma_scores(close, PARAMS)
        self.assertEqual(scores["ma7_score"].iloc[-1], 1.0)               # 짧은 이평선은 이격이 커서 -1~+1 끝에 닿는다
        # 긴 이평선은 이격이 평균에 희석되고, 급등한 날이 σ60에도 들어가 분모도 커지므로 1까지 가지 않는다
        self.assertTrue(0.0 < scores["ma120_score"].iloc[-1] < 1.0)

    def test_constant_price_gives_nan_not_infinity(self):
        idx = pd.bdate_range("2025-01-01", periods=200)
        close = pd.Series(100.0, index=idx)
        scores = calc_ma_scores(close, PARAMS)
        self.assertTrue(scores.isna().all().all())                       # 변동성 0 -> 계산하지 않는다
        self.assertFalse(np.isinf(scores.values).any())

    def test_short_history_gives_nan(self):
        idx = D_IDX[:100]
        scores = calc_ma_scores(self.close.loc[idx], PARAMS)
        self.assertTrue(scores["ma120_score"].isna().all())               # 120일이 안 됨
        self.assertTrue(scores["ma7_score"].iloc[:60].isna().all())       # σ60은 수익률 60개가 필요
        self.assertFalse(np.isnan(scores["ma7_score"].iloc[-1]))

    def test_zero_volume_gives_nan(self):
        vol = self.volume.copy()
        vol.iloc[self.i] = 0.0
        self.assertTrue(np.isnan(calc_volume_scores(self.close, vol, PARAMS).iloc[self.i]))
        zeros = pd.Series(0.0, index=self.close.index)
        self.assertTrue(calc_volume_scores(self.close, zeros, PARAMS).isna().all())


class BuilderTest(unittest.TestCase):
    def setUp(self):
        self.close, self.volume, self.market, self.us = make_data()
        self.prices = pd.DataFrame({"close": self.close, "volume": self.volume})
        self.d = date(2026, 10, 30)                                      # 금요일 -> 대상일 월요일
        self.t = CAL.next_trading_day(self.d)

    def test_frame_shape_and_columns(self):
        targets = targets_for(KR[-30:-1])
        frame = build_feature_frame(self.prices, self.market, self.us, targets, PARAMS)
        self.assertEqual(list(frame.columns), FEATURE_COLUMNS + ["target_date"])
        self.assertEqual(frame.index.name, "base_date")
        self.assertEqual(len(frame), 29)
        self.assertEqual(frame["target_date"].tolist(), list(targets.values))

    def test_single_row_equals_frame_row(self):
        row = build_features(self.prices, self.market, self.us, self.d, self.t, PARAMS)
        full = build_feature_frame(self.prices, self.market, self.us, targets_for(KR[:-1]), PARAMS)
        expected = full.loc[pd.Timestamp(self.d)]
        for name in FEATURE_COLUMNS:
            self.assertAlmostEqual(row.scores[name], float(expected[name]), places=12, msg=name)
        self.assertTrue(row.complete)
        self.assertEqual((row.base_date, row.target_date), (self.d, self.t))

    def test_incomplete_when_history_is_short(self):
        short = self.prices.iloc[:100]
        d = short.index[-1].date()
        row = build_features(short, self.market, self.us, d, CAL.next_trading_day(d), PARAMS)
        self.assertFalse(row.complete)
        self.assertIn("ma120_score", row.missing)
        self.assertIsNotNone(row.scores["ma7_score"])

    def test_us_score_depends_on_target_date(self):
        mon = build_features(self.prices, self.market, self.us, self.d, self.t, PARAMS)           # T = 월요일 -> 금요일 세션
        later = build_features(self.prices, self.market, self.us, self.d, self.t + timedelta(days=1), PARAMS)   # T = 화요일 -> 월요일 세션
        self.assertNotEqual(mon.scores["us_score"], later.scores["us_score"])
        self.assertEqual(mon.scores["ma7_score"], later.scores["ma7_score"])                     # 나머지 점수는 같다

    def test_no_lookahead_leak(self):
        base = build_features(self.prices, self.market, self.us, self.d, self.t, PARAMS)
        d, t = pd.Timestamp(self.d), pd.Timestamp(self.t)
        prices2, market2, us2 = self.prices.copy(), self.market.copy(), self.us.copy()
        prices2.loc[prices2.index > d] *= 5.0                            # 기준일 이후 종목 데이터를 크게 바꿈
        market2.loc[market2.index > d] *= 3.0                            # 기준일 이후 지수
        us2.loc[us2.index >= t] *= 4.0                                   # 대상일 이후 미국 세션
        changed = build_features(prices2, market2, us2, self.d, self.t, PARAMS)
        self.assertEqual(changed.scores, base.scores)                    # 완전히 같아야 한다
        truncated = build_features(self.prices.loc[:d], self.market.loc[:d], self.us.loc[: t - pd.Timedelta(days=1)], self.d, self.t, PARAMS)
        self.assertEqual(truncated.scores, base.scores)

    def test_frame_has_no_leak_either(self):
        targets = targets_for(KR[-40:-1])
        base = build_feature_frame(self.prices, self.market, self.us, targets, PARAMS)
        cut = pd.Timestamp(KR[-20])
        prices2, market2 = self.prices.copy(), self.market.copy()
        prices2.loc[prices2.index > cut] *= 7.0
        market2.loc[market2.index > cut] *= 2.0
        changed = build_feature_frame(prices2, market2, self.us, targets, PARAMS)
        upto = base.index <= cut
        for name in ["ma7_score", "ma14_score", "ma30_score", "ma120_score", "market_score", "market5_score", "volume_score"]:
            pd.testing.assert_series_equal(base.loc[upto, name], changed.loc[upto, name], check_names=False)


class CrossCheckWithM0ScriptTest(unittest.TestCase):
    """app/features의 점수가 M0에서 분포를 확인한 스크립트의 점수와 같은 값인지 확인한다."""

    @classmethod
    def setUpClass(cls):
        path = PROJECT_ROOT / "scripts" / "m0_score_distribution.py"
        spec = importlib.util.spec_from_file_location("m0_score_distribution", path)
        cls.sd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.sd)

    def test_same_scores_as_m0_script(self):
        close, volume, market, us = make_data()
        sd = self.sd
        params = {"ma_k": PARAMS.ma_k, "mkt_div": PARAMS.market_div, "us_div": PARAMS.us_div, "vol_base": PARAMS.volume_ln_base}
        prices_cap = pd.DataFrame({"Close": close, "Volume": volume})
        us_raw = sd.us_series(us, D_IDX, params["us_div"])
        script = sd.raw_scores(prices_cap, market, us_raw, params).iloc[:-1].clip(-1, 1)   # 마지막 날은 대상일을 몰라 제외
        targets = pd.Series(D_IDX[1:], index=D_IDX[:-1])
        app = build_feature_frame(pd.DataFrame({"close": close, "volume": volume}), market, us, targets, PARAMS)
        mapping = {"ma7": "ma7_score", "ma14": "ma14_score", "ma30": "ma30_score", "ma120": "ma120_score",
                   "market": "market_score", "market5": "market5_score", "us": "us_score", "volume": "volume_score"}
        for old, new in mapping.items():
            a, b = script[old], app[new]
            both_nan = a.isna() & b.isna()
            self.assertTrue(((a - b).abs() < 1e-12).where(~both_nan, True).all(), f"{old} != {new}")
            self.assertEqual(int(a.isna().sum()), int(b.isna().sum()), old)       # 계산할 수 없는 날도 같다


if __name__ == "__main__":
    unittest.main()
