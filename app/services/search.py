"""종목 검색(자동완성). 종목명 또는 종목코드로 찾는다. 프레임워크와 무관한 순수 로직이다.

- 종목은 약 2,800개라서 매 검색마다 DB를 읽지 않고, StockIndex가 목록을 메모리에 들고 있다가 일정 시간마다 다시 읽는다.
- 검색 규칙: 공백과 대소문자는 무시한다. 순위는 코드 일치, 이름 일치, 코드 앞부분 일치, 이름 앞부분 일치, 이름 포함 순이다.
  같은 순위 안에서는 지원 종목, 이미 편입된 종목, 짧은 이름, 이름 순으로 정렬한다.
- 결과의 state:
    ready        지원 대상이고 이미 일봉이 적재됨 (바로 보여 줄 수 있음)
    available    지원 대상이지만 아직 편입 전 (선택하면 일봉을 받아 오는 로딩이 필요함)
    unsupported  지원하지 않음 (ETF, 우선주, 상장폐지 등)
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable

DEFAULT_LIMIT = 10


@dataclass(frozen=True)
class StockRow:
    """검색 색인에 들고 있는 종목 한 줄(DB 세션이 닫혀도 안전하게 쓰려고 복사해 둔다)."""
    code: str
    name: str
    market: str
    is_active: bool
    is_tracked: bool


@dataclass(frozen=True)
class StockItem:
    code: str
    name: str
    market: str
    state: str          # ready | available | unsupported


def normalize(text: str) -> str:
    return "".join(str(text).split()).casefold()


def state_of(row) -> str:
    if not row.is_active:
        return "unsupported"
    return "ready" if row.is_tracked else "available"


def _rank(row, q: str, qn: str) -> int | None:
    code = row.code.casefold()
    name = normalize(row.name)
    if code == qn:
        return 0
    if name == qn:
        return 1
    if code.startswith(qn):
        return 2
    if name.startswith(qn):
        return 3
    if qn in name:
        return 4
    return None


def search_stocks(stocks: Iterable, query: str, limit: int = DEFAULT_LIMIT) -> list[StockItem]:
    qn = normalize(query or "")
    if not qn or limit <= 0:
        return []
    scored = []
    for row in stocks:
        rank = _rank(row, query, qn)
        if rank is None:
            continue
        key = (rank, 0 if row.is_active else 1, 0 if row.is_tracked else 1, len(row.name), row.name, row.code)
        scored.append((key, row))
    scored.sort(key=lambda x: x[0])
    return [StockItem(r.code, r.name, r.market, state_of(r)) for _, r in scored[:limit]]


def load_stock_rows(ctx) -> list[StockRow]:
    """stocks 테이블 전체를 읽어 색인용 목록으로 만든다."""
    from .refresh import _db

    db = _db(ctx.db)
    with ctx.scope() as session:
        return [StockRow(s.code, s.name, s.market, bool(s.is_active), bool(s.is_tracked)) for s in db.list_stocks(session)]


class StockIndex:
    """종목 목록 메모리 색인. ttl초가 지나면 다음 검색 때 다시 읽고, invalidate()로 바로 무효화할 수도 있다."""

    def __init__(self, loader: Callable[[], list], ttl: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self._loader, self._ttl, self._clock = loader, ttl, clock
        self._rows: list | None = None
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    def rows(self) -> list:
        with self._lock:
            if self._rows is None or self._clock() - self._loaded_at >= self._ttl:
                self._rows = list(self._loader())
                self._loaded_at = self._clock()
            return self._rows

    def invalidate(self) -> None:
        with self._lock:
            self._rows = None

    def search(self, query: str, limit: int = DEFAULT_LIMIT) -> list[StockItem]:
        return search_stocks(self.rows(), query, limit)
