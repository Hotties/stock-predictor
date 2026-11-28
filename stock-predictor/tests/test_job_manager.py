"""화면 요청 작업(JobManager) 테스트: 종목 편입, 전체 갱신, 중복 요청 합치기. 가짜 저장소 + 가능하면 SQLite.

금요일(11/6) 10:00에는 기준일 11/5, 대상일 11/6 구간이 열려 있다.
"""
import unittest
from concurrent.futures import Future
from datetime import datetime

from app.jobs.manager import JobManager
from app.jobs.run_refresh import run_refresh
from app.model.weights import V0_VERSION
from app.collectors.stock_master import fetch_stock_master
from app.services.onboarding import sync_master
from app.services.search import StockIndex, StockRow
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend, price_df
from tests.test_jobs import BASE2, CAL, DAYS1, SETTINGS, JobContext, frames, make_fdr, noop

FRI_OPEN = datetime(2026, 11, 6, 10, 0)


class InlineExecutor:
    """submit하면 바로 실행한다."""
    def submit(self, fn, *a, **kw):
        f = Future()
        try:
            f.set_result(fn(*a, **kw))
        except BaseException as exc:  # noqa: BLE001
            f.set_exception(exc)
        return f

    def shutdown(self, **kw):
        pass


class QueueExecutor:
    """submit한 것을 쌓아 두었다가 run_all로 한꺼번에 실행한다(중복 요청 시험용)."""
    def __init__(self):
        self.queue = []

    def submit(self, fn, *a, **kw):
        self.queue.append((fn, a, kw))
        return Future()

    def run_all(self):
        while self.queue:
            fn, a, kw = self.queue.pop(0)
            fn(*a, **kw)

    def shutdown(self, **kw):
        pass


def refresh_without_backup(ctx):
    rep = run_refresh(ctx, backup_fn=None)
    return ("failed" if rep.status == "failed" else "done"), f"종목 {rep.stocks_ok}개, 실패 {len(rep.stocks_failed)}건"


class ManagerCases:
    def make_backend(self):
        raise NotImplementedError

    def setUp(self):
        self.be = self.make_backend()
        self.addCleanup(self.be.close)
        self.db = self.be.db
        self.logs = []
        self.loads = 0
        self.index = StockIndex(self._count_loader)

    def _count_loader(self):
        self.loads += 1
        return [StockRow("005930", "삼성전자", "KOSPI", True, False)]

    def ctx(self, fdr=None, now=FRI_OPEN):
        return JobContext(settings=SETTINGS, calendar=CAL, scope=self.be.scope, db=self.db, fdr=fdr or make_fdr(), sleep=noop,
                          now_fn=lambda: now, logger=self.logs.append)

    def sync(self, ctx):
        master = fetch_stock_master(fdr=ctx.fdr, settings=SETTINGS.collector, sleep=noop)
        with self.be.scope() as s:
            sync_master(s, master, db=self.db)

    def manager(self, ctx, executor=None):
        return JobManager(ctx, index=self.index, executor=executor or InlineExecutor(), refresh_fn=refresh_without_backup)

    def stock(self, code):
        with self.be.scope() as s:
            return self.db.get_stock(s, code)

    def prediction(self, code):
        with self.be.scope() as s:
            return self.db.get_prediction(s, code, BASE2, V0_VERSION)

    # ---------------------------------------------------------------- 편입
    def test_load_new_stock_creates_data_and_prediction(self):
        ctx = self.ctx()
        self.sync(ctx)
        mgr = self.manager(ctx)
        self.assertEqual(mgr.start_refresh().status, "done")        # 지수를 먼저 채워 둔다(편입 종목은 아직 없음)
        self.assertFalse(self.stock("005930").is_tracked)
        job = mgr.start_load("005930")
        self.assertEqual((job.status, job.finished, job.kind, job.code), ("done", True, "load", "005930"), job.message)
        self.assertIn("준비되었습니다", job.message)
        self.assertTrue(self.stock("005930").is_tracked)
        self.assertIsNotNone(self.prediction("005930"))
        self.assertIs(mgr.get(job.id), job)
        self.assertEqual(job.to_dict()["status"], "done")

    def test_load_without_index_data_still_succeeds_with_note(self):
        ctx = self.ctx()
        self.sync(ctx)
        job = self.manager(ctx).start_load("005930")                # 지수가 아직 없어 예측은 보류
        self.assertEqual(job.status, "done")
        self.assertIn("예측 보류", job.message)
        self.assertIsNone(self.prediction("005930"))

    def test_load_unknown_and_unsupported(self):
        ctx = self.ctx()
        self.sync(ctx)
        mgr = self.manager(ctx)
        with self.assertRaises(KeyError):
            mgr.start_load("999999")
        with self.be.scope() as sess:
            self.db.set_stock_flags(sess, "196170", is_active=False)
        etf = "196170"
        job = mgr.start_load(etf)
        self.assertEqual((job.status, job.finished), ("unsupported", True))
        self.assertIn("지원하지 않는", job.message)

    def test_new_listing_is_unsupported_but_tracked(self):
        fdr = make_fdr(frames(("005930",), DAYS1[-50:]))
        ctx = self.ctx(fdr)
        self.sync(ctx)
        job = self.manager(ctx).start_load("005930")
        self.assertEqual(job.status, "unsupported")
        self.assertIn("지원하지 않는", job.message)
        self.assertTrue(self.stock("005930").is_tracked)            # 편입해 두면 121거래일이 되는 날 자동으로 지원된다

    def test_collector_failure_is_reported(self):
        fdr = make_fdr(fail_times={"005930": 99})
        ctx = self.ctx(fdr)
        self.sync(ctx)
        job = self.manager(ctx).start_load("005930")
        self.assertEqual(job.status, "failed")
        self.assertIn("받아오지 못했습니다", job.message)
        self.assertFalse(self.stock("005930").is_tracked)

    def test_unexpected_error_becomes_failed_job(self):
        ctx = self.ctx()
        self.sync(ctx)

        def boom(_ctx):
            raise RuntimeError("터짐")

        mgr = JobManager(ctx, index=self.index, executor=InlineExecutor(), refresh_fn=boom)
        job = mgr.start_refresh()
        self.assertEqual(job.status, "failed")
        self.assertIn("예상하지 못한 오류", job.message)
        self.assertIsNone(mgr._active.get(("refresh",)))            # 실패한 뒤에는 다시 시작할 수 있다
        self.assertNotEqual(mgr.start_refresh().id, job.id)

    # ---------------------------------------------------------------- 중복 요청
    def test_duplicate_requests_share_one_job_until_finished(self):
        ctx = self.ctx()
        self.sync(ctx)
        ex = QueueExecutor()
        mgr = self.manager(ctx, ex)
        a, b = mgr.start_load("005930"), mgr.start_load("005930")
        self.assertIs(a, b)
        self.assertEqual((a.status, len(ex.queue)), ("queued", 1))
        other = mgr.start_load("196170")
        self.assertIsNot(other, a)                                   # 다른 종목은 별개 작업
        r1, r2 = mgr.start_refresh(), mgr.start_refresh()
        self.assertIs(r1, r2)
        ex.run_all()
        self.assertEqual((a.status, other.status, r1.status), ("done", "done", "done"))
        again = mgr.start_load("005930")                             # 끝난 뒤의 요청은 새 작업
        self.assertIsNot(again, a)
        self.assertEqual(again.status, "queued")

    # ---------------------------------------------------------------- 갱신과 색인
    def test_refresh_job_and_latest_refresh(self):
        ctx = self.ctx()
        self.sync(ctx)
        mgr = self.manager(ctx)
        self.assertIsNone(mgr.latest_refresh())
        job = mgr.start_refresh()
        self.assertEqual((job.status, mgr.latest_refresh()), ("done", job))
        self.assertIn("종목 0개", job.message)

    def test_index_is_invalidated_after_jobs(self):
        ctx = self.ctx()
        self.sync(ctx)
        mgr = self.manager(ctx)
        self.index.search("삼성")
        self.assertEqual(self.loads, 1)
        mgr.start_load("005930")
        self.index.search("삼성")
        self.assertEqual(self.loads, 2)                              # 작업이 끝나면 목록을 다시 읽는다

    def test_old_finished_jobs_are_dropped(self):
        ctx = self.ctx()
        self.sync(ctx)
        mgr = JobManager(ctx, index=self.index, executor=InlineExecutor(), refresh_fn=refresh_without_backup, max_jobs=3)
        ids = [mgr.start_refresh().id for _ in range(5)]
        self.assertIsNone(mgr.get(ids[0]))
        self.assertIsNotNone(mgr.get(ids[-1]))


class ManagerFakeTest(ManagerCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class ManagerSqliteTest(ManagerCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
