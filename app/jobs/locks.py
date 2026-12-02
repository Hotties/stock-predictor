"""중복 실행 방지.

- job_lock(name)  : 같은 프로그램 안에서 같은 작업이 겹쳐 돌지 않게 한다(스레드 잠금).
- stock_lock(code): 같은 종목에 요청이 몰려도 편입 작업은 한 번에 하나만 돈다.
- claim_run / finish_run: pipeline_runs 기록으로 "실행 중"을 표시하고, 비정상 종료로 남은 오래된 기록은 정리한다.
  중복 방지는 DB의 UNIQUE 제약(active_job)이 맡으므로 서버가 여러 개여도 유효하다.
- beat_run: 작업이 도는 동안 주기적으로 "살아 있다"는 신호(하트비트)를 쓴다. 신호가 stale_run_minutes 넘게 끊기면 죽은 것으로 본다.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import timedelta

from ..services.refresh import _db
from .context import JobContext

_guard = threading.Lock()
_job_locks: dict[str, threading.Lock] = {}
_stock_locks: dict[str, threading.Lock] = {}


@contextmanager
def job_lock(name: str):
    """with job_lock('refresh') as acquired: 잠금을 얻지 못하면 acquired가 False(기다리지 않는다)."""
    with _guard:
        lock = _job_locks.setdefault(name, threading.Lock())
    acquired = lock.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


def stock_lock(code: str) -> threading.Lock:
    """with stock_lock('005930'): 같은 종목의 작업은 차례로 하나씩 한다(기다린다)."""
    with _guard:
        return _stock_locks.setdefault(code, threading.Lock())


def claim_run(ctx: JobContext, job: str) -> int | None:
    """실행 기록을 시작한다. 이미 실행 중이면 None. 오래된 running 기록은 먼저 failed로 닫는다.

    "실행 중인가?"를 따로 묻지 않고 start_run이 DB의 UNIQUE 제약으로 한 번에 판정한다(서버가 둘이어도 하나만 통과).
    오래된 기록 정리와 시작을 다른 트랜잭션으로 나눈 것은, 시작이 막혀 롤백돼도 정리는 남기려는 것이다.
    """
    db = _db(ctx.db)
    now = ctx.now()
    stale = timedelta(minutes=ctx.settings.runtime.stale_run_minutes)
    with ctx.scope() as session:
        closed = db.close_stale_runs(session, job, now, stale)
    if closed:
        ctx.logger(f"경고: {job}의 오래된 실행 기록 {closed}건을 비정상 종료로 닫았습니다")
    with ctx.scope() as session:
        return db.start_run(session, job, now)


def beat_run(ctx: JobContext, run_id: int | None) -> bool:
    """실행 기록에 "아직 살아 있다"는 신호를 쓴다(하트비트). 자기 트랜잭션으로 바로 커밋해서 다른 프로세스가 볼 수 있다.

    False는 신호를 쓰지 못했다는 뜻이다: 기록이 없거나(run_id 없음), 생존 신호가 오래 끊겨 다른 쪽이 비정상 종료로 닫은 경우.
    신호 실패가 작업을 멈추게 하지는 않는다(경고만 남기고 작업은 계속한다).
    """
    if run_id is None:
        return False
    db = _db(ctx.db)
    try:
        with ctx.scope() as session:
            alive = db.touch_run(session, run_id, ctx.now())
    except Exception as exc:  # noqa: BLE001
        ctx.logger(f"경고: 생존 신호를 쓰지 못했습니다(작업은 계속합니다): {exc!r}")
        return False
    if not alive:
        ctx.logger(f"경고: 실행 기록 {run_id}가 이미 닫혀 있습니다(생존 신호가 오래 끊겨 비정상 종료로 처리된 것일 수 있습니다)")
    return alive


def finish_run(ctx: JobContext, run_id: int | None, status: str, rows: int | None = None, message: str | None = None) -> None:
    if run_id is None:
        return
    db = _db(ctx.db)
    with ctx.scope() as session:
        db.finish_run(session, run_id, status, processed_rows=rows, message=(message or "")[:2000] or None, now=ctx.now())
