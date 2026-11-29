"""화면이 요청하는 작업(종목 편입, 전체 갱신)을 백그라운드로 돌리고 진행 상태를 알려 준다. 웹 프레임워크와 무관하다.

- start_load(code)   : 아직 편입되지 않은 종목의 일봉을 받아 오고, 예측 구간이면 예측까지 만든다.
- start_refresh()    : 전체 갱신(run_refresh + 예측 생성). 서버를 시작할 때 한 번 돌린다.
- get(job_id)        : 진행 상태. status는 queued | running | done | failed | unsupported.
- 같은 종목의 load, 또는 refresh가 이미 대기·실행 중이면 새 작업을 만들지 않고 그 작업을 돌려준다.
- 작업 상태는 메모리에만 둔다(서버를 다시 켜면 사라진다). 실행 기록은 run_onboard, run_refresh가 pipeline_runs에 남긴다.
- executor를 주입할 수 있어서 테스트에서는 즉시 실행하는 것으로 바꾼다.
"""
from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Callable

from ..services.refresh import _db
from .context import JobContext
from .prediction_hook import PredictionHook
from .run_onboard import run_onboard
from .run_refresh import run_refresh

ACTIVE = ("queued", "running")


@dataclass
class JobState:
    id: str
    kind: str                    # load | refresh
    code: str | None
    status: str = "queued"       # queued | running | done | failed | unsupported
    message: str = ""
    created_at: str = ""
    finished_at: str | None = None

    @property
    def finished(self) -> bool:
        return self.status not in ACTIVE

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "code": self.code, "status": self.status, "message": self.message,
                "finished": self.finished, "created_at": self.created_at, "finished_at": self.finished_at}


def default_refresh(ctx: JobContext) -> tuple[str, str]:
    """run_refresh + 예측 생성 훅을 돌리고 (status, 요약 문구)를 돌려준다."""
    hook = PredictionHook()
    rep = run_refresh(ctx, hooks=[hook])
    if rep.status == "skipped_running":
        return "done", "다른 갱신이 이미 실행 중이라 건너뛰었습니다"
    fails = len(rep.stocks_failed) + len(rep.index_failed)
    text = f"종목 {rep.stocks_ok}개 갱신, 실패 {fails}건, 새 행 {rep.rows_written}개. 예측: {hook.summary()}"
    return ("failed" if rep.status == "failed" else "done"), text


class JobManager:
    def __init__(self, ctx: JobContext, *, index=None, executor=None,
                 refresh_fn: Callable[[JobContext], tuple[str, str]] = default_refresh, max_jobs: int = 200):
        self.ctx, self.index, self.refresh_fn, self.max_jobs = ctx, index, refresh_fn, max_jobs
        self._executor = executor or ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")
        self._jobs: OrderedDict[str, JobState] = OrderedDict()
        self._active: dict[tuple, JobState] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ 조회
    def get(self, job_id: str) -> JobState | None:
        with self._lock:
            return self._jobs.get(job_id)

    def latest_refresh(self) -> JobState | None:
        with self._lock:
            return next((j for j in reversed(self._jobs.values()) if j.kind == "refresh"), None)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------ 시작
    def start_load(self, code: str) -> JobState:
        """종목 편입 작업을 시작한다. 없는 종목이면 KeyError. 지원하지 않는 종목은 작업 없이 바로 unsupported."""
        db = _db(self.ctx.db)
        with self.ctx.scope() as session:
            stock = db.get_stock(session, code)
        if stock is None:
            raise KeyError(code)
        if not stock.is_active:
            job = self._new("load", code)
            self._finish(job, "unsupported", "지원하지 않는 종목입니다")
            return job
        return self._start(("load", code), "load", code, lambda job: self._run_load(job))

    def start_refresh(self) -> JobState:
        return self._start(("refresh",), "refresh", None, lambda job: self._run_refresh(job))

    # ------------------------------------------------------------ 내부
    def _now_iso(self) -> str:
        return self.ctx.now().isoformat(timespec="seconds")

    def _new(self, kind: str, code: str | None) -> JobState:
        job = JobState(uuid.uuid4().hex[:12], kind, code, created_at=self._now_iso())
        with self._lock:
            self._jobs[job.id] = job
            while len(self._jobs) > self.max_jobs:
                old = next((k for k, j in self._jobs.items() if j.finished), None)
                if old is None:
                    break
                del self._jobs[old]
        return job

    def _start(self, key: tuple, kind: str, code, runner) -> JobState:
        with self._lock:
            cur = self._active.get(key)
            if cur is not None and cur.status in ACTIVE:
                return cur
        job = self._new(kind, code)
        with self._lock:
            cur = self._active.get(key)
            if cur is not None and cur.status in ACTIVE:      # 동시에 들어온 요청: 먼저 등록된 작업을 쓴다
                return cur
            self._active[key] = job
        self._executor.submit(self._guarded, job, key, runner)
        return job

    def _finish(self, job: JobState, status: str, message: str) -> None:
        job.message, job.finished_at = message, self._now_iso()
        job.status = status                                   # 마지막에 바꿔서, 상태가 finished일 때는 문구가 이미 있다

    def _guarded(self, job: JobState, key: tuple, runner) -> None:
        job.status = "running"
        try:
            runner(job)
        except Exception as exc:  # noqa: BLE001  (작업의 예상 밖 오류는 화면에 문구로 알린다)
            self.ctx.logger(f"작업 오류 {job.kind} {job.code}: {exc!r}")
            self._finish(job, "failed", f"예상하지 못한 오류가 났습니다. 잠시 후 다시 시도해 주세요. ({exc!r})")
        finally:
            if self.index is not None:
                self.index.invalidate()
            with self._lock:
                if self._active.get(key) is job:
                    del self._active[key]

    def _run_load(self, job: JobState) -> None:
        out = run_onboard(self.ctx, job.code)
        if out.status == "failed":
            self._finish(job, "failed", f"데이터를 받아오지 못했습니다. 잠시 후 다시 시도해 주세요. ({out.error})")
            return
        res = out.result
        if res.status == "not_found":
            self._finish(job, "failed", "종목을 찾을 수 없습니다")
            return
        if res.status == "excluded" or (res.decision is not None and not res.decision.supported):
            msg = res.decision.message if res.decision is not None and res.decision.message else "지원하지 않는 종목입니다"
            self._finish(job, "unsupported", msg)
            return
        with self.ctx.scope() as session:
            note = PredictionHook()(self.ctx, session, SimpleNamespace(code=job.code))
        self._finish(job, "done", "준비되었습니다" + (f" ({note})" if note else ""))

    def _run_refresh(self, job: JobState) -> None:
        status, text = self.refresh_fn(self.ctx)
        self._finish(job, status, text)
