"""M4 모델 등록: 미국 점수만 쓰는 v1을 검증하고 DB에 등록한다(합격하면 활성화).

실행(프로젝트 폴더, 가상환경 켠 상태, STOCK_DB_PASSWORD 설정):
  python -m scripts.m4_register              # 검증 -> 등록 -> 합격하면 활성화
  python -m scripts.m4_register --no-activate  # 등록만 하고 활성화는 하지 않음

활성화되면 다음 갱신부터 예측은 v1로 만들고, v0는 비교용으로 함께 저장한다(화면에는 v1만 보인다).
"""
import argparse

from app.jobs.context import build_context
from app.model.dataset import load_panel
from app.model.register import register_v1


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-activate", action="store_true")
    args = ap.parse_args()
    ctx = build_context()
    with ctx.scope() as s:
        panel = load_panel(s, ctx.calendar, ctx.settings, db=ctx.db)
    if panel.empty:
        print("학습용 표가 비었습니다.")
        return
    with ctx.scope() as s:
        r = register_v1(s, panel, db=ctx.db, activate=not args.no_activate)
    print(f"모델 {r.version}: {'합격' if r.ok else '불합격'}")
    for x in r.reasons:
        print("  -", x)
    print(f"학습 {r.fit['train_start']} ~ {r.fit['train_end']}, {r.fit['n_train']:,}행, alpha {r.fit['alpha']:.1f}")
    print("가중치:", {k: round(v, 4) for k, v in r.weights.items() if v != 0.0})
    print("활성화됨" if r.activated else "활성화하지 않음")


if __name__ == "__main__":
    main()
