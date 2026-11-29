"""예측 함수와 v0 가중치 테스트."""
import math
import unittest
from datetime import date

import numpy as np
import pandas as pd

from app.features.builder import FEATURE_COLUMNS
from app.features.common import latest_sigma
from app.model.predict import COMPONENTS, INTERCEPT, component_of, normal_cdf, predict
from app.model.weights import V0_VERSION, V0_WEIGHTS, ensure_v0_model
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend

SCORES = {
    "ma7_score": 0.5, "ma14_score": -0.2, "ma30_score": 0.1, "ma120_score": 0.8,
    "market_score": -0.4, "market5_score": 0.3, "us_score": 0.9, "volume_score": -0.6,
}


def manual(scores, weights):
    return sum(weights[component_of(c)] * scores[c] for c in FEATURE_COLUMNS) + weights.get(INTERCEPT, 0.0)


class PredictFormulaTest(unittest.TestCase):
    def test_return_is_intercept_plus_weighted_sum(self):
        weights = dict(V0_WEIGHTS, intercept=0.02)
        r = predict(SCORES, weights, 0.02, 50000.0)
        self.assertAlmostEqual(r.pred_return_pct, manual(SCORES, weights), places=12)
        # v0 손계산: 0.3*0.9 + 0.1*(-0.4) + 0.05*0.3 + (-0.05)*0.5 + 0*(-0.2) + 0.05*0.1 + 0.05*0.8 + 0.05*(-0.6) + 0.02
        expected = 0.27 - 0.04 + 0.015 - 0.025 + 0.0 + 0.005 + 0.04 - 0.03 + 0.02
        self.assertAlmostEqual(r.pred_return_pct, expected, places=12)

    def test_contributions_sum_to_prediction(self):
        r = predict(SCORES, V0_WEIGHTS, 0.02, 100.0)
        self.assertEqual(set(r.contributions), set(COMPONENTS) | {INTERCEPT})
        self.assertAlmostEqual(sum(r.contributions.values()), r.pred_return_pct, places=12)
        self.assertAlmostEqual(r.contributions["us"], 0.3 * 0.9, places=12)

    def test_up_probability_uses_normal_cdf_of_return_over_sigma(self):
        zero = {c: 0.0 for c in FEATURE_COLUMNS}
        self.assertAlmostEqual(predict(zero, V0_WEIGHTS, 0.02, 100.0).up_prob, 0.5, places=12)      # 예상 0% -> 50%
        # 예상 등락률이 +1σ(= σ60 x 100 %p)이면 Φ(1) = 0.8413447
        w = {k: 0.0 for k in V0_WEIGHTS}
        w["intercept"] = 2.0                                          # 예상 +2.0%, σ60 = 0.02 -> 1σ
        up = predict(zero, w, 0.02, 100.0).up_prob
        self.assertAlmostEqual(up, 0.8413447, places=6)
        w["intercept"] = -2.0
        self.assertAlmostEqual(predict(zero, w, 0.02, 100.0).up_prob, 1 - 0.8413447, places=6)       # 대칭
        self.assertAlmostEqual(normal_cdf(0.0), 0.5)
        self.assertAlmostEqual(normal_cdf(1.96), 0.9750021, places=6)

    def test_price_range_is_plus_minus_one_sigma_around_expected_price(self):
        zero = {c: 0.0 for c in FEATURE_COLUMNS}
        w = {k: 0.0 for k in V0_WEIGHTS}
        w["intercept"] = 1.0                                          # 예상 +1.0%
        r = predict(zero, w, 0.02, 50000.0)
        self.assertAlmostEqual(r.price_low, 50000.0 * (1 + 0.01 - 0.02), places=6)    # 49,500
        self.assertAlmostEqual(r.price_high, 50000.0 * (1 + 0.01 + 0.02), places=6)   # 51,500
        self.assertEqual(r.sigma60, 0.02)

    def test_price_low_never_below_zero(self):
        zero = {c: 0.0 for c in FEATURE_COLUMNS}
        w = {k: 0.0 for k in V0_WEIGHTS}
        w["intercept"] = -50.0
        self.assertEqual(predict(zero, w, 0.9, 1000.0).price_low, 0.0)

    def test_unknown_sigma_keeps_return_but_drops_probability_and_range(self):
        for sigma in (None, 0.0, float("nan")):
            r = predict(SCORES, V0_WEIGHTS, sigma, 100.0)
            self.assertAlmostEqual(r.pred_return_pct, manual(SCORES, V0_WEIGHTS), places=12)
            self.assertEqual((r.up_prob, r.price_low, r.price_high, r.sigma60), (None, None, None, None))

    def test_missing_score_or_weight_is_an_error(self):
        broken = dict(SCORES, ma120_score=None)
        with self.assertRaises(ValueError) as cm:
            predict(broken, V0_WEIGHTS, 0.02, 100.0)
        self.assertIn("ma120_score", str(cm.exception))
        with self.assertRaises(ValueError):
            predict(dict(SCORES, us_score=float("nan")), V0_WEIGHTS, 0.02, 100.0)
        with self.assertRaises(ValueError) as cm:
            predict(SCORES, {k: v for k, v in V0_WEIGHTS.items() if k != "us"}, 0.02, 100.0)
        self.assertIn("us", str(cm.exception))

    def test_intercept_defaults_to_zero(self):
        w = {k: v for k, v in V0_WEIGHTS.items() if k != "intercept"}
        self.assertAlmostEqual(predict(SCORES, w, 0.02, 100.0).pred_return_pct, manual(SCORES, w), places=12)

    def test_v0_weights_cover_every_score(self):
        self.assertEqual(set(V0_WEIGHTS), set(COMPONENTS) | {"intercept"})
        self.assertEqual(V0_WEIGHTS["us"], 0.30)                      # 확정한 가설값
        self.assertEqual(V0_WEIGHTS["ma7"], -0.05)

    def test_latest_sigma(self):
        idx = pd.bdate_range("2025-01-01", periods=100)
        close = pd.Series(100 * np.cumprod(1 + np.random.default_rng(0).normal(0, 0.02, 100)), index=idx)
        expected = close.pct_change().iloc[-60:].std()
        self.assertAlmostEqual(latest_sigma(close, 60), expected, places=12)
        self.assertIsNone(latest_sigma(close.iloc[:30], 60))          # 수익률이 60개가 안 됨


class V0ModelCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db

    def test_registers_and_activates_once(self):
        with self.be.scope() as s:
            self.assertEqual(ensure_v0_model(s, db=self.db), V0_VERSION)
        with self.be.scope() as s:
            active = self.db.get_active_model(s)
            self.assertEqual((active.version, active.method), (V0_VERSION, "formula"))
            self.assertEqual(active.weights, V0_WEIGHTS)
            ensure_v0_model(s, db=self.db)                              # 다시 불러도 같다
        with self.be.scope() as s:
            self.assertEqual(self.db.get_active_model(s).weights, V0_WEIGHTS)

    def test_does_not_overwrite_weights_or_steal_activation(self):
        with self.be.scope() as s:
            ensure_v0_model(s, db=self.db)
            self.db.upsert_model_version(s, "v1-ridge", "ridge")
            self.db.set_model_weights(s, "v1-ridge", dict(V0_WEIGHTS, us=0.5))
            self.db.activate_model(s, "v1-ridge")
            self.db.set_model_weights(s, V0_VERSION, dict(V0_WEIGHTS, us=9.9))   # 누군가 v0를 고쳐 놓은 경우
        with self.be.scope() as s:
            ensure_v0_model(s, db=self.db)
            self.assertEqual(self.db.get_active_model(s).version, "v1-ridge")   # 다른 활성 버전을 뺏지 않는다
            self.assertEqual(self.db.get_model_weights(s, V0_VERSION)["us"], 9.9)  # 이미 있는 v0는 덮어쓰지 않는다


class V0ModelFakeTest(V0ModelCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class V0ModelSqliteTest(V0ModelCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
