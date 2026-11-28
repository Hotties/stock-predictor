"""M2 확인용 조회 스크립트: 저장된 점수와 예측이 정상인지 요약해서 보여 준다(읽기만 하고 DB를 바꾸지 않는다).

실행(프로젝트 폴더, 가상환경 켠 상태, STOCK_DB_PASSWORD 설정):
  python -m scripts.m2_check            # 가장 최근 기준일의 예측 요약
  python -m scripts.m2_check --top 10   # 예상 수익률 상·하위 10종목 표시
"""
import argparse

import pandas as pd
from sqlalchemy import select

from app.db.models import FeatureDaily, Prediction, Stock
from app.features.builder import FEATURE_COLUMNS
from app.jobs.context import build_context


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=5)
    args = ap.parse_args()
    ctx = build_context()
    pd.set_option("display.width", 160)
    pd.set_option("display.max_columns", 20)
    with ctx.scope() as s:
        preds = pd.read_sql(select(Prediction), s.connection())
        feats = pd.read_sql(select(FeatureDaily), s.connection())
        names = dict(s.execute(select(Stock.code, Stock.name)).all())
    print(f"예측 {len(preds)}건, 점수 {len(feats)}행")
    if preds.empty:
        print("예측이 아직 없습니다. 예측 구간(미국 마감 후 ~ 대상일 16:30)에 python -m app.jobs.run_refresh를 실행하세요.")
        return

    print("\n[기준일 -> 대상일별 예측 수 / 실제값 채운 수 / 적중 수]")
    g = preds.groupby(["base_date", "target_date", "version"]).agg(
        n=("code", "count"), settled=("actual_close", "count"), hits=("hit", lambda x: int(x.fillna(False).sum())))
    print(g.to_string())

    last = preds["base_date"].max()
    cur = preds[preds["base_date"] == last].copy()
    cur["name"] = cur["code"].map(names)
    print(f"\n[가장 최근 기준일 {last} 예측 {len(cur)}건]")
    print("예상 수익률(%) 분포:")
    print(cur["pred_return_pct"].astype(float).describe().round(4).to_string())
    up = int((cur["pred_return_pct"].astype(float) > 0).sum())
    print(f"상승 예상 {up}, 하락 예상 {len(cur) - up}")
    print("상승확률 분포:", cur["up_prob"].astype(float).describe().round(4)[["min", "50%", "max"]].to_dict())
    cols = ["code", "name", "base_close", "pred_return_pct", "up_prob", "price_low", "price_high"]
    srt = cur.sort_values("pred_return_pct", ascending=False)
    print(f"\n예상 수익률 상위 {args.top}:\n{srt[cols].head(args.top).to_string(index=False)}")
    print(f"\n예상 수익률 하위 {args.top}:\n{srt[cols].tail(args.top).to_string(index=False)}")

    f = feats[feats["base_date"] == last]
    print(f"\n[기준일 {last} 점수 분포 ({len(f)}종목)] 한계값(|점수|>=0.999) 비율이 높으면 상수 조정이 필요하다는 신호")
    rows = []
    for c in FEATURE_COLUMNS:
        x = f[c].astype(float)
        rows.append({"점수": c, "평균": x.mean(), "표준편차": x.std(), "최소": x.min(), "최대": x.max(),
                     "한계값 비율": (x.abs() >= 0.999).mean(), "비어 있음": int(x.isna().sum())})
    print(pd.DataFrame(rows).round(4).to_string(index=False))

    done = preds[preds["actual_close"].notna()]
    print(f"\n[적중 기록] 실제값 채운 예측 {len(done)}건", end="")
    if len(done):
        rate = done["hit"].astype(float).mean()
        print(f", 적중률 {rate:.1%} (표본이 작으면 의미 없음)")
        print(f"예상 수익률과 실제 수익률의 상관: {done['pred_return_pct'].astype(float).corr(done['actual_return_pct'].astype(float)):.3f}")
    else:
        print(" (대상일 종가 확정 후 갱신하면 채워집니다)")

    dup = preds.duplicated(["code", "base_date", "version"]).sum()
    print(f"\n[점검] 중복 예측 {dup}건(0이어야 함), 점수가 비어 있는 행 {int(f[FEATURE_COLUMNS].isna().any(axis=1).sum())}개")


if __name__ == "__main__":
    main()
