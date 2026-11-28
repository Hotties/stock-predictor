"""웹 API (FastAPI). 실행:
  uvicorn app.api.main:create_server_app --factory --reload
브라우저에서 http://127.0.0.1:8000/docs 로 API를 직접 눌러 볼 수 있다.

  create_server_app : 운영용. 서버를 시작할 때 전체 갱신(run_refresh)을 백그라운드로 한 번 돌린다.
  create_app        : 같은 API인데 시작 갱신을 하지 않는다(테스트와 개발용).

이 파일은 얇게 유지한다. 실제 계산과 조회는 app/services와 app/jobs의 함수가 하고, 여기서는 요청을 받아 넘기고 JSON으로 돌려준다.
"""
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from ..jobs.context import JobContext, build_context
from ..jobs.manager import JobManager
from ..services.search import StockIndex, load_stock_rows
from ..services.stock_view import DEFAULT_DAYS, get_stock_view


WEB_DIR = Path(__file__).resolve().parents[2] / "web"


def create_app(ctx: JobContext | None = None, *, manager: JobManager | None = None, refresh_on_start: bool = False,
               web_dir: Path | None = WEB_DIR):
    from fastapi import FastAPI, HTTPException, Query
    from fastapi.staticfiles import StaticFiles

    ctx = ctx or build_context()
    index = StockIndex(lambda: load_stock_rows(ctx))
    manager = manager or JobManager(ctx, index=index)

    @asynccontextmanager
    async def lifespan(_app):
        if refresh_on_start:
            manager.start_refresh()
        yield
        manager.shutdown()

    app = FastAPI(title="주가 예측(주관)", lifespan=lifespan)
    app.state.ctx, app.state.stock_index, app.state.jobs = ctx, index, manager

    @app.get("/api/health")
    def health():
        refresh = manager.latest_refresh()
        return {"status": "ok", "now": ctx.now().isoformat(timespec="seconds"), "stocks": len(index.rows()),
                "refresh": refresh.to_dict() if refresh else None}

    @app.get("/api/search")
    def search(q: str = Query("", max_length=50), limit: int = Query(10, ge=1, le=30)):
        return {"query": q, "items": [asdict(i) for i in index.search(q, limit)]}

    @app.get("/api/stocks/{code}")
    def stock_detail(code: str, days: int = Query(DEFAULT_DAYS, ge=20, le=870)):
        with ctx.scope() as session:
            view = get_stock_view(session, code, ctx.calendar, ctx.now(), ctx.settings, days=days, db=ctx.db)
        if view is None:
            raise HTTPException(status_code=404, detail="존재하지 않는 종목코드입니다")
        return view

    @app.post("/api/stocks/{code}/load", status_code=202)
    def load_stock(code: str):
        """처음 보는 종목의 일봉을 받아 오는 작업을 시작한다. 돌려받은 id로 /api/jobs/{id}를 확인한다."""
        try:
            job = manager.start_load(code)
        except KeyError:
            raise HTTPException(status_code=404, detail="존재하지 않는 종목코드입니다") from None
        return job.to_dict()

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str):
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="작업을 찾을 수 없습니다(서버가 다시 시작되었을 수 있습니다)")
        return job.to_dict()

    # 화면 파일(web/). API 경로를 먼저 등록한 뒤에 마지막으로 붙여서, /api/...가 가려지지 않게 한다.
    if web_dir is not None and Path(web_dir).is_dir():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app


def create_server_app():
    return create_app(refresh_on_start=True)
