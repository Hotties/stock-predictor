"""예측 생성, 실제값 채우기, 화면용 예측 고르기 테스트. 가짜 저장소 + 가능하면 SQLite로 돌린다.

달력은 test_calendar의 가짜 달력(한국 휴장 2026-10-09, 미국 휴장 2026-11-04(수)). 2026-11-03은 화요일이다.
  화요일(11/3) 구간: 기준일 11/2(월), 미국 세션 11/2, 열림 11/3 07:00 ~ 닫힘 11/3 16:30
"""
import unittest
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from app.features.builder import FEATURE_COLUMNS, build_features
from app.features.common import latest_sigma
from app.model.predict import predict
from app.model.weights import V0_VERSION, V0_WEIGHTS, ensure_v0_model
from app.services.prediction import create_prediction, fill_actuals, select_prediction_to_show
from app.settings import Settings
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend, kr_days
from tests.test_calendar import make

CAL = make()
SETTINGS = Settings()
CODE = "005930"
BASE, TARGET = date(2026, 11, 2), date(2026, 11, 3)
OPEN_NOW = datetime(2026, 11, 3, 10, 0)           # 화요일 장중: 구간이 열려 있음
BEFORE_OPEN = datetime(2026, 11, 3, 6, 0)         # 화요일 06:00: 대기 구간(미국 마감 전)
AFTER_CLOSE = datetime(2026, 11, 3, 20, 30)        # 화요일 장 마감 후: 화요일 종가 확정


def walk(days, vol, base, seed):
    rng = np.random.default_rng(seed)
    close = base * np.cumprod(1 + rng.normal(0, vol, len(days)))
    return pd.Series(close, index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]))


def price_frame(days, seed=1):
    close = walk(days, 0.02, 1000.0, seed)
    rng = np.random.default_rng(seed + 100)
    return pd.DataFrame({
        "open": close, "high": close, "low": close, "close": close,
        "volume": rng.integers(1000, 9000, len(days)).astype(float),
        "change_pct": (close.pct_change() * 100).round(4),
    })


def index_frame(days, base, seed):
    close = walk(days, 0.01, base, seed).round(4)
    return pd.DataFrame({"close": close, "change_pct": (close.pct_change() * 100).round(4)})


def us_days(start, end):
    return [d for d in (start + timedelta(days=i) for i in range((end - start).days + 1)) if d.weekday() < 5 and d != date(2026, 11, 4)]


class PredictionCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db

    def seed(self, price_end=BASE, market_end=BASE, us_end=BASE, n=870, market="KOSPI", active=True):
        """종목·시장 지수·미국 지수를 DB에 넣는다. 끝나는 날짜를 바꿔 '데이터가 아직 안 들어온' 경우를 만든다."""
        start = CAL.start_date_for_history(BASE, n)
        with self.be.scope() as s:
            self.db.upsert_stocks(s, [{"code": CODE, "name": "삼성전자", "market": market, "is_active": active}])
            self.db.upsert_prices(s, CODE, price_frame(kr_days(CAL, start, price_end)))
            self.db.upsert_index(s, market, index_frame(kr_days(CAL, start, market_end), 2500.0, 3))
            self.db.upsert_index(s, "US500", index_frame(us_days(start - timedelta(days=5), us_end), 5000.0, 4))

    def create(self, now=OPEN_NOW):
        with self.be.scope() as s:
            return create_prediction(s, CODE, CAL, now, SETTINGS, db=self.db)

    def pred_rows(self):
        with self.be.scope() as s:
            return [p for p in (self.db.get_prediction(s, CODE, BASE, V0_VERSION),) if p is not None]

    # ---------------------------------------------------------------- create_prediction
    def test_creates_prediction_with_expected_values(self):
        self.seed()
        out = self.create()
        self.assertEqual((out.status, out.version), ("created", V0_VERSION))
        self.assertEqual((out.window.base_date, out.window.target_date, out.window.us_date), (BASE, TARGET, BASE))
        # 같은 데이터로 따로 계산한 값과 같아야 한다
        with self.be.scope() as s:
            prices = self.db.get_prices(s, CODE, end=BASE)
            market = self.db.get_index(s, "KOSPI", end=BASE)
            us = self.db.get_index(s, "US500", end=BASE)
        row = build_features(prices, market["close"], us["close"], BASE, TARGET, SETTINGS.scoring)
        self.assertTrue(row.complete)
        expected = predict(row.scores, V0_WEIGHTS, latest_sigma(prices["close"], 60), float(prices["close"].iloc[-1]))
        self.assertAlmostEqual(out.prediction.pred_return_pct, expected.pred_return_pct, places=12)
        self.assertAlmostEqual(out.prediction.up_prob, expected.up_prob, places=12)
        with self.be.scope() as s:
            p = self.db.get_prediction(s, CODE, BASE, V0_VERSION)
            self.assertEqual(p.target_date, TARGET)
            self.assertAlmostEqual(p.base_close, float(prices["close"].iloc[-1]), places=2)
            self.assertAlmostEqual(p.pred_return_pct, expected.pred_return_pct, places=4)   # DB는 소수 4자리
            self.assertIsNone(p.actual_close)
            feats = self.db.get_features(s, CODE)
            self.assertEqual(len(feats), 1)                                                  # 점수도 저장된다
            self.assertEqual(feats.index[0], pd.Timestamp(BASE))
            self.assertEqual(feats["target_date"].iloc[0], pd.Timestamp(TARGET))
            for name in FEATURE_COLUMNS:
                self.assertAlmostEqual(feats[name].iloc[0], row.scores[name], places=4, msg=name)
            self.assertEqual(self.db.get_active_model(s).version, V0_VERSION)               # v0가 등록·활성화됨

    def activate_v1(self, us_weight=0.5):
        with self.be.scope() as s:
            ensure_v0_model(s, db=self.db)
            self.db.upsert_model_version(s, "v1-us", "ridge")
            self.db.set_model_weights(s, "v1-us", {**{k: 0.0 for k in V0_WEIGHTS}, "us": us_weight, "intercept": 0.1})
            self.db.activate_model(s, "v1-us")

    def test_shadow_v0_saved_alongside_active_model(self):
        self.seed()
        self.activate_v1()
        out = self.create()
        self.assertEqual((out.status, out.version), ("created", "v1-us"))
        with self.be.scope() as s:
            v1 = self.db.get_prediction(s, CODE, BASE, "v1-us")
            v0 = self.db.get_prediction(s, CODE, BASE, V0_VERSION)
            prices = self.db.get_prices(s, CODE, end=BASE)
            market = self.db.get_index(s, "KOSPI", end=BASE)
            us = self.db.get_index(s, "US500", end=BASE)
        row = build_features(prices, market["close"], us["close"], BASE, TARGET, SETTINGS.scoring)
        sigma = latest_sigma(prices["close"], 60)
        exp0 = predict(row.scores, V0_WEIGHTS, sigma, float(prices["close"].iloc[-1]))
        self.assertAlmostEqual(v0.pred_return_pct, exp0.pred_return_pct, places=4)       # v0는 v0 가중치로 계산된다
        self.assertAlmostEqual(v1.pred_return_pct, 0.5 * row.scores["us_score"] + 0.1, places=4)
        self.assertEqual(self.create(OPEN_NOW + timedelta(hours=1)).status, "exists")      # 다시 불러도 늘지 않는다

    def test_no_extra_row_when_v0_is_active(self):
        self.seed()
        self.create()
        with self.be.scope() as s:
            self.assertIsNotNone(self.db.get_prediction(s, CODE, BASE, V0_VERSION))
        self.assertEqual(len(self.pred_rows()), 1)

    def test_screen_shows_only_active_model_and_actuals_fill_both(self):
        self.seed(price_end=TARGET)
        self.activate_v1()
        self.create()
        with self.be.scope() as s:
            shown = select_prediction_to_show(s, CODE, CAL, OPEN_NOW, db=self.db)
        self.assertEqual((shown.kind, shown.prediction.version), ("current", "v1-us"))
        with self.be.scope() as s:
            fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
            both = [self.db.get_prediction(s, CODE, BASE, v) for v in ("v1-us", V0_VERSION)]
        self.assertTrue(all(p.actual_close is not None and p.hit is not None for p in both))   # shadow도 결과가 채워진다

    def test_second_call_does_not_create_again(self):
        self.seed()
        self.assertEqual(self.create().status, "created")
        again = self.create(OPEN_NOW + timedelta(hours=2))
        self.assertEqual((again.status, again.version), ("exists", V0_VERSION))
        self.assertEqual(len(self.pred_rows()), 1)

    def test_closed_outside_window(self):
        self.seed()
        out = self.create(BEFORE_OPEN)                       # 미국 마감 전
        self.assertEqual(out.status, "closed")
        self.assertEqual(out.next_open_at, datetime(2026, 11, 3, 7, 0))
        self.assertIsNone(out.window)
        self.assertEqual(self.create(AFTER_CLOSE).status, "closed")   # 대상일 장 마감 후
        self.assertEqual(self.pred_rows(), [])

    def test_open_on_weekend_before_monday(self):
        self.seed(price_end=date(2026, 10, 30), market_end=date(2026, 10, 30), us_end=date(2026, 10, 30))
        with self.be.scope() as s:
            out = create_prediction(s, CODE, CAL, datetime(2026, 10, 31, 8, 0), SETTINGS, db=self.db)   # 토요일 08:00
        self.assertEqual(out.status, "created")
        self.assertEqual((out.window.base_date, out.window.target_date), (date(2026, 10, 30), date(2026, 11, 2)))

    def test_not_ready_when_data_is_missing(self):
        prev = date(2026, 10, 30)
        for kwargs, word in [({"price_end": prev}, "일봉"), ({"market_end": prev}, "KOSPI"), ({"us_end": prev}, "미국")]:
            be = self.make_backend()
            self.addCleanup(be.close)
            self.be, self.db = be, be.db
            self.seed(**kwargs)
            out = self.create()
            self.assertEqual(out.status, "not_ready", kwargs)
            self.assertIn(word, out.reason)
            self.assertEqual(self.pred_rows(), [])                 # 만들지 않는다
        # 데이터가 채워진 뒤 다시 부르면 만들어진다(같은 구간 안에서)
        self.seed()
        self.assertEqual(self.create(OPEN_NOW + timedelta(hours=3)).status, "created")

    def test_us_data_for_target_day_or_later_is_not_required(self):
        self.seed(us_end=date(2026, 11, 2))                          # 미국 11/2 세션까지만 있으면 충분(11/3 세션은 아직 진행 중)
        self.assertEqual(self.create().status, "created")

    def test_insufficient_when_history_is_short(self):
        self.seed(n=100)                                              # ma120을 계산할 수 없다
        out = self.create()
        self.assertEqual(out.status, "insufficient")
        self.assertIn("ma120_score", out.missing)
        self.assertEqual(self.pred_rows(), [])
        with self.be.scope() as s:
            self.assertTrue(self.db.get_features(s, CODE).empty)

    def test_unsupported_or_unknown_stock(self):
        self.seed(active=False)
        self.assertEqual(self.create().status, "unsupported")
        with self.be.scope() as s:
            out = create_prediction(s, "999999", CAL, OPEN_NOW, SETTINGS, db=self.db)
        self.assertEqual(out.status, "unsupported")

    def test_kosdaq_stock_uses_kosdaq_index(self):
        self.seed(market="KOSDAQ")
        self.assertEqual(self.create().status, "created")            # KOSDAQ 지수로 계산(KOSPI 지수는 DB에 없다)

    # ---------------------------------------------------------------- fill_actuals
    def test_fill_actuals_waits_for_confirmed_close(self):
        self.seed()
        self.assertEqual(self.create().status, "created")
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, datetime(2026, 11, 3, 12, 0), db=self.db)      # 아직 대상일 종가 확정 전
        self.assertEqual((rep.settled, rep.pending), (0, 0))
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)                       # 확정 시각이 지났지만 일봉이 아직 DB에 없다
        self.assertEqual((rep.settled, rep.pending), (0, 1))
        self.assertIsNone(self.pred_rows()[0].actual_close)

    def test_fill_actuals_records_return_and_hit(self):
        self.seed()
        out = self.create()
        sign_pred = (out.prediction.pred_return_pct > 0) - (out.prediction.pred_return_pct < 0)
        with self.be.scope() as s:
            base_close = self.db.get_close_on(s, CODE, BASE)
            up = pd.DataFrame({"open": [base_close * 1.02], "high": [base_close * 1.02], "low": [base_close * 1.02],
                               "close": [round(base_close * 1.02, 2)], "volume": [5000.0], "change_pct": [2.0]},
                              index=pd.DatetimeIndex([pd.Timestamp(TARGET)]))
            self.db.upsert_prices(s, CODE, up)                                        # 대상일 종가 +2%
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
        self.assertEqual((rep.settled, rep.pending), (1, 0))
        p = self.pred_rows()[0]
        self.assertAlmostEqual(p.actual_close, round(base_close * 1.02, 2), places=2)
        self.assertAlmostEqual(p.actual_return_pct, (round(base_close * 1.02, 2) / base_close - 1) * 100, places=3)
        self.assertEqual(bool(p.hit), sign_pred > 0)                                  # 실제 +2%이므로 예상이 양수면 적중
        with self.be.scope() as s:
            self.assertEqual(fill_actuals(s, CAL, AFTER_CLOSE, db=self.db).settled, 0)   # 다시 불러도 이미 채운 건 건드리지 않음

    def _put_target_close(self, close):
        with self.be.scope() as s:
            frame = pd.DataFrame({"open": [close], "high": [close], "low": [close], "close": [close],
                                  "volume": [5000.0], "change_pct": [0.0]}, index=pd.DatetimeIndex([pd.Timestamp(TARGET)]))
            self.db.upsert_prices(s, CODE, frame)

    def test_fill_actuals_revises_when_close_changes_later(self):
        """확정 전 종가로 채운 실제값은, 일봉이 고쳐지면 다음 호출에서 지금 일봉 기준으로 다시 계산된다."""
        self.seed()
        self.create()
        with self.be.scope() as s:
            base_close = self.db.get_close_on(s, CODE, BASE)
        self._put_target_close(round(base_close * 1.02, 2))                            # 확정 전 값: +2%
        with self.be.scope() as s:
            self.assertEqual(fill_actuals(s, CAL, AFTER_CLOSE, db=self.db).settled, 1)
        first = self.pred_rows()[0]
        self.assertEqual((first.hit is not None), True)
        self._put_target_close(round(base_close * 0.97, 2))                            # 나중에 확정된 값: -3%
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
        self.assertEqual((rep.settled, rep.revised), (0, 1))
        p = self.pred_rows()[0]
        self.assertAlmostEqual(p.actual_close, round(base_close * 0.97, 2), places=2)
        self.assertAlmostEqual(p.actual_return_pct, (round(base_close * 0.97, 2) / base_close - 1) * 100, places=3)
        sign_pred = (p.pred_return_pct > 0) - (p.pred_return_pct < 0)
        self.assertEqual(bool(p.hit), sign_pred < 0)                                   # 실제가 하락으로 바뀌었으니 적중도 따라 바뀐다

    def test_fill_actuals_leaves_unchanged_alone(self):
        self.seed()
        self.create()
        with self.be.scope() as s:
            base_close = self.db.get_close_on(s, CODE, BASE)
        self._put_target_close(round(base_close * 1.02, 2))
        with self.be.scope() as s:
            fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
        self.assertEqual((rep.settled, rep.revised), (0, 0))                           # 같은 값이면 고치지 않는다

    def test_fill_actuals_does_not_revise_old_predictions(self):
        """다시 확인하는 기간(RESETTLE_LOOKBACK_DAYS)보다 오래된 예측은 건드리지 않는다."""
        self.seed()
        self.create()
        with self.be.scope() as s:
            base_close = self.db.get_close_on(s, CODE, BASE)
        self._put_target_close(round(base_close * 1.02, 2))
        with self.be.scope() as s:
            fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
        self._put_target_close(round(base_close * 0.97, 2))
        with self.be.scope() as s:
            rep = fill_actuals(s, CAL, datetime(2026, 12, 31, 18, 0), db=self.db)      # 대상일에서 한 달 넘게 지난 시점
        self.assertEqual(rep.revised, 0)
        self.assertAlmostEqual(self.pred_rows()[0].actual_close, round(base_close * 1.02, 2), places=2)

    def test_hit_rule_signs(self):
        self.seed()
        with self.be.scope() as s:
            ensure_v0_model(s, db=self.db)
            for base, pred in [(date(2026, 10, 28), 0.5), (date(2026, 10, 29), -0.5), (date(2026, 10, 30), 0.0)]:
                self.db.upsert_prediction(s, {"code": CODE, "base_date": base, "target_date": CAL.next_trading_day(base),
                                              "version": V0_VERSION, "base_close": 1000.0, "pred_return_pct": pred})
            # 종가를 직접 정한다: 10/28=1000, 10/29=990, 10/30=980, 11/2=970 (매일 하락)
            days = [date(2026, 10, 28), date(2026, 10, 29), date(2026, 10, 30), date(2026, 11, 2)]
            closes = [1000.0, 990.0, 980.0, 970.0]
            frame = pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes,
                                  "volume": [1000.0] * 4, "change_pct": [0.0] * 4},
                                 index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]))
            self.db.upsert_prices(s, CODE, frame)
        with self.be.scope() as s:
            fill_actuals(s, CAL, AFTER_CLOSE, db=self.db)
            by_base = {b: self.db.get_prediction(s, CODE, b, V0_VERSION) for b in (date(2026, 10, 28), date(2026, 10, 29), date(2026, 10, 30))}
        self.assertFalse(by_base[date(2026, 10, 28)].hit)       # 예상 +, 실제 -(종가가 1원 낮음)
        self.assertTrue(by_base[date(2026, 10, 29)].hit)        # 예상 -, 실제 -
        self.assertFalse(by_base[date(2026, 10, 30)].hit)       # 예상 0, 실제 -(둘 다 0이 아니면 부호가 다르다)

    # ---------------------------------------------------------------- select_prediction_to_show
    def test_select_current_pending_previous_none(self):
        self.seed()
        with self.be.scope() as s:
            none = select_prediction_to_show(s, CODE, CAL, OPEN_NOW, db=self.db)
        self.assertEqual(none.kind, "none")                                            # 활성 모델이 없다
        self.assertTrue(none.readonly)
        with self.be.scope() as s:
            ensure_v0_model(s, db=self.db)
            self.db.upsert_prediction(s, {"code": CODE, "base_date": date(2026, 10, 30), "target_date": date(2026, 11, 2),
                                          "version": V0_VERSION, "base_close": 1000.0, "pred_return_pct": 0.3})
        with self.be.scope() as s:
            pend = select_prediction_to_show(s, CODE, CAL, OPEN_NOW, db=self.db)       # 구간은 열렸는데 이번 예측은 아직 없음
        self.assertEqual(pend.kind, "pending")
        self.assertEqual(pend.prediction.target_date, date(2026, 11, 2))               # 직전 구간의 예측을 읽기 전용으로
        self.assertTrue(pend.readonly)
        self.assertEqual(self.create().status, "created")
        with self.be.scope() as s:
            cur = select_prediction_to_show(s, CODE, CAL, OPEN_NOW, db=self.db)
        self.assertEqual((cur.kind, cur.prediction.target_date, cur.readonly), ("current", TARGET, False))
        self.assertEqual(cur.window.target_date, TARGET)
        with self.be.scope() as s:
            prev = select_prediction_to_show(s, CODE, CAL, AFTER_CLOSE, db=self.db)    # 대기 구간
        self.assertEqual((prev.kind, prev.prediction.target_date, prev.readonly), ("previous", TARGET, True))
        self.assertIsNotNone(prev.state.next_open_at)
        with self.be.scope() as s:
            early = select_prediction_to_show(s, CODE, CAL, BEFORE_OPEN, db=self.db)   # 화요일 06:00: 마지막 구간(월)의 예측
        self.assertEqual((early.kind, early.prediction.target_date), ("previous", date(2026, 11, 2)))
        with self.be.scope() as s:
            other = select_prediction_to_show(s, "000660", CAL, AFTER_CLOSE, db=self.db)
        self.assertEqual(other.kind, "none")                                           # 다른 종목은 예측이 없다


class PredictionFakeTest(PredictionCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class PredictionSqliteTest(PredictionCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
