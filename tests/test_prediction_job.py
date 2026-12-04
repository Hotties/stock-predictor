"""갱신 작업에 예측 생성 훅을 연결한 흐름 테스트. 가짜 저장소 + 가능하면 SQLite.

수요일(11/4) 장 마감 후에 일봉을 받아 둔 뒤, 금요일(11/6) 10:00에 갱신하면 기준일 11/5, 대상일 11/6 구간이 열려 있다.
"""
import unittest
from datetime import date, datetime, timedelta

from app.jobs.prediction_hook import PredictionHook
from app.jobs.run_refresh import run_refresh
from app.model.weights import V0_VERSION
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend
from tests.backends import RangeFakeFdr, index_df, kr_days, price_df
from tests.test_collectors import master_listings
from tests.test_jobs import (BASE2, CAL, DAYS1, NOW1, SETTINGS, START2, TRACKED, JobContext, fetch_stock_master,
                             make_fdr, noop, onboard_stock, sync_master)

FRI_OPEN = datetime(2026, 11, 6, 10, 0)      # 금요일 장중: 대상일 11/6 구간이 열려 있다
FRI_CLOSED = datetime(2026, 11, 6, 20, 30)    # 금요일 장 마감 후: 구간 밖
MON_OPEN = datetime(2026, 11, 9, 10, 0)      # 다음 월요일 장중(대상일 11/9)


class JobPredictionCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db
        self.logs = []

    def ctx(self, fdr, now):
        return JobContext(settings=SETTINGS, calendar=CAL, scope=self.be.scope, db=self.db, fdr=fdr, sleep=noop,
                          now_fn=lambda: now, logger=self.logs.append)

    def initial_state(self):
        master = fetch_stock_master(fdr=make_fdr(), settings=SETTINGS.collector, sleep=noop)
        fdr1 = RangeFakeFdr(prices={c: price_df(DAYS1) for c in TRACKED})
        with self.be.scope() as s:
            sync_master(s, master, db=self.db)
        for code in TRACKED:
            with self.be.scope() as s:
                onboard_stock(s, code, CAL, NOW1, SETTINGS, fdr=fdr1, sleep=noop, db=self.db)

    def prediction(self, code, base):
        with self.be.scope() as s:
            return self.db.get_prediction(s, code, base, V0_VERSION)

    def test_refresh_creates_predictions_and_is_idempotent(self):
        self.initial_state()
        hook = PredictionHook()
        rep = run_refresh(self.ctx(make_fdr(), FRI_OPEN), backup_fn=None, hooks=[hook])
        self.assertEqual((rep.status, rep.stocks_ok, rep.stocks_failed), ("success", 2, []))
        self.assertEqual(hook.counts["created"], 2, hook.summary())
        for code in TRACKED:
            p = self.prediction(code, BASE2)
            self.assertIsNotNone(p, code)
            self.assertEqual(p.target_date, date(2026, 11, 6))
            self.assertIsNone(p.actual_close)
        with self.be.scope() as s:
            self.assertEqual(len(self.db.get_features(s, "005930")), 1)
        hook2 = PredictionHook()                                           # 같은 구간에서 다시 실행
        rep2 = run_refresh(self.ctx(make_fdr(), FRI_OPEN), backup_fn=None, hooks=[hook2])
        self.assertEqual(rep2.status, "success")
        self.assertEqual((hook2.counts["exists"], hook2.counts["created"]), (2, 0))

    def test_outside_window_creates_nothing(self):
        self.initial_state()
        hook = PredictionHook()
        rep = run_refresh(self.ctx(make_fdr(), FRI_CLOSED), backup_fn=None, hooks=[hook])
        self.assertEqual(rep.status, "success")
        self.assertEqual((hook.counts["closed"], hook.counts["created"]), (2, 0))
        self.assertIsNone(self.prediction("005930", BASE2))
        self.assertEqual([w for w in rep.warnings if "예측 보류" in w], [])      # 구간 밖은 경고가 아니다

    def test_actuals_are_filled_on_the_next_refresh(self):
        self.initial_state()
        run_refresh(self.ctx(make_fdr(), FRI_OPEN), backup_fn=None, hooks=[PredictionHook()])
        # 월요일 장중에 갱신하면 금요일(11/6) 종가가 확정·적재되어 있으므로 지난 예측의 실제값이 채워진다
        end = date(2026, 11, 6)
        days = kr_days(CAL, START2, end)
        us = [d for d in (START2 + timedelta(days=i) for i in range((end - START2).days + 1)) if d.weekday() < 5 and d != date(2026, 11, 4)]
        fdr = RangeFakeFdr(listings=master_listings(), prices={
            **{c: price_df(days) for c in TRACKED},
            "KS11": index_df(days), "KQ11": index_df(days, 800.0), "US500": index_df(us, 5000.0)})
        hook = PredictionHook()
        rep = run_refresh(self.ctx(fdr, MON_OPEN), backup_fn=None, hooks=[hook])
        self.assertEqual(rep.status, "success", rep.stocks_failed)
        self.assertEqual(hook.settled, 2, hook.summary())
        p = self.prediction("005930", BASE2)
        self.assertIsNotNone(p.actual_close)
        self.assertIsNotNone(p.hit)
        self.assertEqual(hook.counts["created"], 2)                         # 월요일 대상 예측도 새로 만들어진다
        self.assertIsNotNone(self.prediction("005930", date(2026, 11, 6)))

    def test_missing_index_data_holds_prediction_with_warning(self):
        self.initial_state()
        fdr = make_fdr()
        fdr.prices.pop("US500")                                             # 미국 지수를 받을 수 없다
        hook = PredictionHook()
        rep = run_refresh(self.ctx(fdr, FRI_OPEN), backup_fn=None, hooks=[hook])
        self.assertEqual(hook.counts["created"], 0)
        self.assertEqual(hook.counts["not_ready"], 2)
        self.assertTrue(any("예측 보류" in w for w in rep.warnings))
        self.assertEqual([s for s, _ in rep.index_failed], ["US500"])


class JobPredictionFakeTest(JobPredictionCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class JobPredictionSqliteTest(JobPredictionCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
