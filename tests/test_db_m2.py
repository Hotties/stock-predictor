"""M2 DB 함수 테스트(점수, 모델 버전·가중치, 예측). 가짜 저장소 + 가능하면 SQLite로 돌린다."""
import unittest
from datetime import date, timedelta

import numpy as np
import pandas as pd

from app.features.builder import FEATURE_COLUMNS
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend

CODE = "005930"


def feature_frame(dates, target_offset=1):
    idx = pd.DatetimeIndex([pd.Timestamp(d) for d in dates], name="base_date")
    rng = np.random.default_rng(0)
    frame = pd.DataFrame(rng.uniform(-1, 1, (len(dates), len(FEATURE_COLUMNS))).round(4), index=idx, columns=FEATURE_COLUMNS)
    frame["target_date"] = idx + pd.Timedelta(days=target_offset)
    return frame[FEATURE_COLUMNS + ["target_date"]]


def pred_row(base, target, version="v0-formula", ret=0.5, **kw):
    row = {"code": CODE, "base_date": base, "target_date": target, "version": version,
           "base_close": 50000.0, "pred_return_pct": ret, "up_prob": 0.55, "price_low": 49000.0, "price_high": 51000.0}
    row.update(kw)
    return row


class M2DbCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db
        with self.be.scope() as s:
            self.db.upsert_stocks(s, [{"code": CODE, "name": "삼성전자", "market": "KOSPI"}])
            self.db.upsert_model_version(s, "v0-formula", "formula")
            self.db.upsert_model_version(s, "v1-ridge", "ridge")

    # ---- features_daily
    def test_features_roundtrip_with_nan_and_update(self):
        dates = [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)]
        frame = feature_frame(dates)
        frame.loc[frame.index[0], "ma120_score"] = np.nan             # 계산할 수 없는 점수
        with self.be.scope() as s:
            self.assertEqual(self.db.upsert_features(s, CODE, frame), 3)
        with self.be.scope() as s:
            got = self.db.get_features(s, CODE)
            self.assertEqual(list(got.columns), ["target_date"] + FEATURE_COLUMNS)
            self.assertEqual(got.index.name, "base_date")
            self.assertEqual(len(got), 3)
            self.assertTrue(np.isnan(got["ma120_score"].iloc[0]))
            pd.testing.assert_frame_equal(got[FEATURE_COLUMNS], frame[FEATURE_COLUMNS], check_freq=False, check_exact=False)
            self.assertEqual(got["target_date"].iloc[1], pd.Timestamp("2026-11-04"))
            self.assertEqual(self.db.get_last_feature_date(s, CODE), date(2026, 11, 4))
        changed = frame.copy()
        changed.loc[changed.index[1], "us_score"] = 0.1234
        with self.be.scope() as s:
            self.db.upsert_features(s, CODE, changed.iloc[[1]])         # 같은 키는 덮어쓴다
        with self.be.scope() as s:
            got = self.db.get_features(s, CODE)
            self.assertEqual(len(got), 3)
            self.assertAlmostEqual(got["us_score"].iloc[1], 0.1234, places=4)

    def test_features_range_delete_and_empty(self):
        dates = [date(2026, 11, 2) + timedelta(days=i) for i in range(5)]
        with self.be.scope() as s:
            self.assertTrue(self.db.get_features(s, CODE).empty)
            self.assertIsNone(self.db.get_last_feature_date(s, CODE))
            self.db.upsert_features(s, CODE, feature_frame(dates))
            part = self.db.get_features(s, CODE, start=date(2026, 11, 3), end=date(2026, 11, 5))
            self.assertEqual(len(part), 3)
            self.assertEqual(self.db.delete_features(s, CODE), 5)
        with self.be.scope() as s:
            self.assertTrue(self.db.get_features(s, CODE).empty)

    # ---- model_versions / model_weights
    def test_model_versions_weights_and_activation(self):
        with self.be.scope() as s:
            self.assertIsNone(self.db.get_active_model(s))
            self.db.set_model_weights(s, "v0-formula", {"us": 0.3, "intercept": 0.0})
            self.assertEqual(self.db.get_model_weights(s, "v0-formula"), {"us": 0.3, "intercept": 0.0})
            self.db.set_model_weights(s, "v0-formula", {"us": 0.4})     # 같은 항목은 덮어쓴다
            self.assertEqual(self.db.get_model_weights(s, "v0-formula"), {"us": 0.4, "intercept": 0.0})
            self.assertEqual(self.db.get_model_weights(s, "없는버전"), {})
            self.db.activate_model(s, "v0-formula")
            self.db.upsert_model_version(s, "v0-formula", "formula", n_days=400)   # 다시 갱신해도 활성 상태는 그대로
        with self.be.scope() as s:
            active = self.db.get_active_model(s)
            self.assertEqual((active.version, active.method, active.is_active), ("v0-formula", "formula", True))
            self.assertEqual(active.weights, {"us": 0.4, "intercept": 0.0})
            self.assertEqual(active.n_days, 400)
            self.db.activate_model(s, "v1-ridge")                       # 하나만 활성
        with self.be.scope() as s:
            self.assertEqual(self.db.get_active_model(s).version, "v1-ridge")
            with self.assertRaises(KeyError):
                self.db.activate_model(s, "v9-없음")
            self.assertEqual(sorted(getattr(v, "version", v) for v in self.db.list_model_versions(s)), ["v0-formula", "v1-ridge"])

    # ---- predictions
    def test_prediction_upsert_get_and_validation(self):
        with self.be.scope() as s:
            self.db.upsert_prediction(s, pred_row(date(2026, 11, 3), date(2026, 11, 4)))
        with self.be.scope() as s:
            p = self.db.get_prediction(s, CODE, date(2026, 11, 3), "v0-formula")
            self.assertEqual((p.target_date, p.base_close, p.pred_return_pct, p.up_prob), (date(2026, 11, 4), 50000.0, 0.5, 0.55))
            self.assertIsNone(p.actual_close)
            self.assertIsNone(p.hit)
            self.assertEqual(self.db.get_prediction_for_target(s, CODE, date(2026, 11, 4), "v0-formula").id, p.id)
            self.assertIsNone(self.db.get_prediction(s, CODE, date(2026, 11, 3), "v1-ridge"))        # 버전이 다르면 없음
            self.assertIsNone(self.db.get_prediction_for_target(s, CODE, date(2026, 11, 9), "v0-formula"))
            with self.assertRaises(ValueError):
                self.db.upsert_prediction(s, {k: v for k, v in pred_row(date(2026, 11, 3), date(2026, 11, 4)).items() if k != "pred_return_pct"})

    def test_reupsert_keeps_actual_values(self):
        with self.be.scope() as s:
            self.db.upsert_prediction(s, pred_row(date(2026, 11, 3), date(2026, 11, 4)))
            p = self.db.get_prediction(s, CODE, date(2026, 11, 3), "v0-formula")
            self.db.set_prediction_actual(s, p.id, 50500.0, 1.0, True)
        with self.be.scope() as s:
            self.db.upsert_prediction(s, pred_row(date(2026, 11, 3), date(2026, 11, 4), ret=0.9))   # 같은 키로 다시 저장
        with self.be.scope() as s:
            p = self.db.get_prediction(s, CODE, date(2026, 11, 3), "v0-formula")
            self.assertEqual(p.pred_return_pct, 0.9)                    # 예측값은 갱신
            self.assertEqual((p.actual_close, p.actual_return_pct, p.hit), (50500.0, 1.0, True))   # 실제값은 유지

    def test_settled_predictions_since_target(self):
        with self.be.scope() as s:
            for b in [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)]:
                self.db.upsert_prediction(s, pred_row(b, b + timedelta(days=1)))
        with self.be.scope() as s:
            self.assertEqual(self.db.get_settled_predictions(s, since_target=date(2026, 11, 1)), [])      # 채운 것이 없으면 비어 있다
            for p in self.db.get_unsettled_predictions(s, target_up_to=date(2026, 11, 5)):
                self.db.set_prediction_actual(s, p.id, 50000.0, 0.5, True)
        with self.be.scope() as s:
            got = self.db.get_settled_predictions(s, since_target=date(2026, 11, 4))
            self.assertEqual([p.target_date for p in got], [date(2026, 11, 4), date(2026, 11, 5)])    # 대상일 기준 경계 포함
            self.assertEqual(self.db.get_settled_predictions(s, since_target=date(2026, 11, 1), code="000660"), [])

    def test_unsettled_and_recent_hits(self):
        base = [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)]
        with self.be.scope() as s:
            for i, b in enumerate(base):
                self.db.upsert_prediction(s, pred_row(b, b + timedelta(days=1), ret=0.1 * (i + 1)))
            self.db.upsert_prediction(s, pred_row(date(2026, 11, 3), date(2026, 11, 4), version="v1-ridge"))
        with self.be.scope() as s:
            pending = self.db.get_unsettled_predictions(s, target_up_to=date(2026, 11, 5))
            self.assertEqual([(p.target_date, p.version) for p in pending],
                             [(date(2026, 11, 3), "v0-formula"), (date(2026, 11, 4), "v0-formula"), (date(2026, 11, 4), "v1-ridge"), (date(2026, 11, 5), "v0-formula")])
            self.assertEqual(self.db.get_unsettled_predictions(s, target_up_to=date(2026, 11, 2)), [])      # 아직 대상일이 안 됨
            self.assertEqual(self.db.get_unsettled_predictions(s, target_up_to=date(2026, 11, 5), code="000660"), [])
            first = pending[0]
            self.db.set_prediction_actual(s, first.id, 49900.0, -0.2, False)
            second = pending[1]
            self.db.set_prediction_actual(s, second.id, 50600.0, 1.2, True)
        with self.be.scope() as s:
            left = self.db.get_unsettled_predictions(s, target_up_to=date(2026, 11, 5))
            self.assertEqual(len(left), 2)                              # 채운 2건은 빠진다
            hits = self.db.get_recent_hits(s, CODE)
            self.assertEqual([h.target_date for h in hits], [date(2026, 11, 4), date(2026, 11, 3)])   # 최근 순
            self.assertEqual([h.hit for h in hits], [True, False])
            self.assertEqual(len(self.db.get_recent_hits(s, CODE, limit=1)), 1)
            self.assertEqual(self.db.get_recent_hits(s, CODE, version="v1-ridge"), [])


class M2DbFakeTest(M2DbCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class M2DbSqliteTest(M2DbCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
