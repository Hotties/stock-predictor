"""종목 검색 테스트: 순수 검색 규칙과 색인(StockIndex), 그리고 저장소에서 읽어 오기."""
import unittest

from app.jobs.context import JobContext
from app.services.search import StockIndex, StockRow, load_stock_rows, normalize, search_stocks
from app.settings import Settings
from tests.backends import HAVE_SQLALCHEMY, FakeBackend, SqliteBackend
from tests.test_calendar import make

ROWS = [
    StockRow("005930", "삼성전자", "KOSPI", True, True),
    StockRow("005935", "삼성전자우", "KOSPI", False, False),
    StockRow("028260", "삼성물산", "KOSPI", True, False),
    StockRow("102110", "TIGER 200", "KOSPI", False, False),
    StockRow("035420", "NAVER", "KOSPI", True, True),
    StockRow("035720", "카카오", "KOSPI", True, True),
    StockRow("196170", "알테오젠", "KOSDAQ", True, True),
    StockRow("000660", "SK하이닉스", "KOSPI", True, True),
    StockRow("003550", "LG", "KOSPI", True, False),
    StockRow("066570", "LG전자", "KOSPI", True, False),
]


def codes(query, limit=10, rows=ROWS):
    return [i.code for i in search_stocks(rows, query, limit)]


class SearchRulesTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("  SK 하이닉스 "), "sk하이닉스")

    def test_empty_or_blank_query(self):
        self.assertEqual(codes(""), [])
        self.assertEqual(codes("   "), [])
        self.assertEqual(search_stocks(ROWS, None), [])
        self.assertEqual(codes("삼성", limit=0), [])

    def test_exact_code_and_code_prefix(self):
        self.assertEqual(codes("005930"), ["005930"])
        self.assertEqual(codes("0059"), ["005930", "005935"])      # 지원 종목이 먼저
        self.assertEqual(codes("035")[:2], ["035720", "035420"])      # 이름이 짧은 종목 먼저

    def test_exact_name_beats_prefix(self):
        self.assertEqual(codes("LG")[0], "003550")                 # 이름 일치가 LG전자(앞부분 일치)보다 앞
        self.assertEqual(codes("lg")[:2], ["003550", "066570"])    # 대소문자 무시

    def test_prefix_before_contains_and_supported_first(self):
        self.assertEqual(codes("삼성"), ["005930", "028260", "005935"])   # 지원·편입 > 지원 > 미지원
        self.assertEqual(codes("전자"), ["005930", "066570", "005935"])   # 이름 포함: 짧은 이름 먼저, 미지원은 뒤

    def test_spaces_and_case_are_ignored(self):
        self.assertEqual(codes("sk 하이닉스"), ["000660"])
        self.assertEqual(codes("tiger200"), ["102110"])
        self.assertEqual(codes(" naver "), ["035420"])

    def test_states(self):
        by = {i.code: i.state for i in search_stocks(ROWS, "삼성")}
        self.assertEqual(by, {"005930": "ready", "028260": "available", "005935": "unsupported"})

    def test_limit_and_no_match(self):
        self.assertEqual(len(codes("0", limit=3)), 3)
        self.assertEqual(codes("없는종목"), [])

    def test_duplicates_in_name_do_not_crash_and_order_is_stable(self):
        rows = [StockRow("000001", "같은이름", "KOSPI", True, True), StockRow("000002", "같은이름", "KOSDAQ", True, True)]
        self.assertEqual(codes("같은", rows=rows), ["000001", "000002"])


class IndexTest(unittest.TestCase):
    def test_reload_after_ttl_and_invalidate(self):
        now = [0.0]
        calls = []

        def loader():
            calls.append(1)
            return ROWS[:1] if len(calls) == 1 else ROWS

        idx = StockIndex(loader, ttl=60, clock=lambda: now[0])
        self.assertEqual([i.code for i in idx.search("삼성")], ["005930"])
        now[0] = 30
        idx.search("삼성")
        self.assertEqual(len(calls), 1)                      # ttl 안에서는 다시 읽지 않는다
        now[0] = 61
        self.assertEqual(len(idx.search("삼성")), 3)
        self.assertEqual(len(calls), 2)
        idx.invalidate()
        idx.search("삼성")
        self.assertEqual(len(calls), 3)


class LoadRowsCases:
    def make_backend(self):
        raise NotImplementedError

    def test_load_rows_from_repo(self):
        be = self.make_backend()
        self.addCleanup(be.close)
        with be.scope() as s:
            be.db.upsert_stocks(s, [
                {"code": "005930", "name": "삼성전자", "market": "KOSPI", "is_active": True},
                {"code": "005935", "name": "삼성전자우", "market": "KOSPI", "is_active": False},
            ])
            be.db.set_stock_flags(s, "005930", is_tracked=True)
        ctx = JobContext(settings=Settings(), calendar=make(), scope=be.scope, db=be.db)
        rows = load_stock_rows(ctx)
        self.assertEqual({r.code: (r.is_active, r.is_tracked) for r in rows}, {"005930": (True, True), "005935": (False, False)})
        self.assertEqual([(i.code, i.state) for i in StockIndex(lambda: load_stock_rows(ctx)).search("삼성")],
                         [("005930", "ready"), ("005935", "unsupported")])


class LoadRowsFakeTest(LoadRowsCases, unittest.TestCase):
    def make_backend(self):
        return FakeBackend()


@unittest.skipUnless(HAVE_SQLALCHEMY, "SQLAlchemy가 설치되어 있지 않아 건너뜀")
class LoadRowsSqliteTest(LoadRowsCases, unittest.TestCase):
    def make_backend(self):
        return SqliteBackend()


if __name__ == "__main__":
    unittest.main()
