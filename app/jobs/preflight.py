"""갱신 작업을 시작하기 전의 사전 점검. 조용히 실패하기 쉬운 환경 문제를 로그에 분명히 남긴다.

작업 스케줄러는 화면 없이 돌기 때문에, 비밀번호 환경변수가 없거나 DB가 꺼져 있으면 아무도 모르게 실패하기 쉽다.
여기서는 (1) 설정만으로 알 수 있는 문제, (2) DB 연결 가능 여부를 점검해 문제 목록을 돌려준다.
"""
from __future__ import annotations

from ..settings import ENV_DB_PASSWORD, Settings


def check_settings(settings: Settings) -> list[str]:
    """설정만 보고 아는 문제. 문제가 없으면 빈 목록."""
    problems: list[str] = []
    if not settings.database.password:
        problems.append(
            f"DB 비밀번호 환경변수 {ENV_DB_PASSWORD}가 비어 있습니다. "
            f"setx {ENV_DB_PASSWORD} \"비밀번호\" 를 실행한 뒤 새 터미널(또는 로그오프 후 다시 로그인)에서 실행하세요"
        )
    return problems


def check_database(ctx) -> list[str]:
    """DB에 실제로 연결해 본다(SELECT 1). 실패하면 이유를 담은 문제 목록."""
    try:
        with ctx.scope() as session:
            from sqlalchemy import text

            session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001  (연결 오류의 종류가 다양함)
        d = ctx.settings.database
        return [f"DB에 연결하지 못했습니다({d.user}@{d.host}:{d.port}/{d.name}): {exc.__class__.__name__}: {str(exc)[:200]}"]
    return []
