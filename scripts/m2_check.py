"""M2 확인용 조회 스크립트: 저장된 점수와 예측이 정상인지 요약해서 보여 준다(읽기만 하고 DB를 바꾸지 않는다).

실행(프로젝트 폴더, 가상환경 켠 상태, STOCK_DB_PASSWORD 설정):
  python -m scripts.m2_check            # 가장 최근 기준일의 예측 요약
  python -m scripts.m2_check --top 10   # 예상 수익률 상·하위 10종목 표시
  python -m scripts.m2_check --version v0-formula   # 특정 모델 버전만(기본: 활성 모델)
  python -m scripts.m2_check --include-all          # 확정 전 종가가 섞인 기준일도 포함해 집계

최근 기준일 요약과 적중 기록은 모델 버전별로 나눠서 보여 준다(활성 모델이 먼저, 비교용 모델은 아래).
"""
import argparse

import pandas as pd
from sqlalchemy import select

from app.db.models import FeatureDaily, ModelVersion, Prediction, Stock
from app.features.builder import FEATURE_COLUMNS
from app.jobs.context import build_context
from app.model.daily_summary import CONTAMINATED_BASE_DATES, summarize_days
from app.model.score_check import date_level_check, score_diagnostics


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--version", default=None, help="이 버전의 예측만 자세히 본다(기본: 활성 모델 먼저, 나머지도 모두)")
    ap.add_argument("--include-all", action="store_true",
                    help="확정 전 종가가 섞인 기준일(%s)도 집계에 포함한다" % ", ".join(CONTAMINATED_BASE_DATES))
    args = ap.parse_args()
    exclude = () if args.include_all else CONTAMINATED_BASE_DATES
    ctx = build_context()
    pd.set_option("display.width", 160)
    pd.set_option("display.max_columns", 20)
    with ctx.scope() as s:
        preds = pd.read_sql(select(Prediction), s.connection())
        feats = pd.read_sql(select(FeatureDaily), s.connection())
        names = dict(s.execute(select(Stock.code, Stock.name)).all())
        active = s.execute(select(ModelVersion.version).where(ModelVersion.is_active == True)).scalars().first()  # noqa: E712
    print(f"예측 {len(preds)}건, 점수 {len(feats)}행")
    if preds.empty:
        print("예측이 아직 없습니다. 예측 구간(미국 마감 후 ~ 대상일 16:30)에 python -m app.jobs.run_refresh를 실행하세요.")
        return

    print("\n[기준일 -> 대상일별 예측 수 / 실제값 채운 수 / 적중 수]")
    g = preds.groupby(["base_date", "target_date", "version"]).agg(
        n=("code", "count"), settled=("actual_close", "count"), hits=("hit", lambda x: int(x.fillna(False).sum())))
    print(g.to_string())

    ds = summarize_days(preds, exclude)
    if not ds["by_day"].empty:
        print(f"\n[날짜 단위 비교] 같은 날 종목은 같이 움직이므로 실질 표본은 날짜 수입니다. 제외한 기준일: {', '.join(ds['excluded']) or '없음'}")
        print(ds["by_day"].round(3).to_string(index=False))
        if not ds["overall"].empty:
            print("\n[제외 후 모델별 합계] (항상상승_기준선: 모든 종목이 오른다고 찍었을 때의 적중률)")
            print(ds["overall"].round(3).to_string())
            print("※ 날짜가 몇 개 안 되면 우열을 말할 수 없습니다.")

    last = preds["base_date"].max()
    versions = sorted(preds["version"].unique(), key=lambda v: (v != active, v))
    if args.version:
        versions = [v for v in versions if v == args.version]
    print(f"\n활성 모델: {active}  /  예측이 있는 모델: {', '.join(sorted(preds['version'].unique()))}")
    for ver in versions:
        tag = "활성" if ver == active else "비교용(shadow)"
        sub = preds[preds["version"] == ver]
        cur = sub[sub["base_date"] == last].copy()
        cur["name"] = cur["code"].map(names)
        print(f"\n==== 모델 {ver} ({tag}) · 기준일 {last} 예측 {len(cur)}건 ====")
        if cur.empty:
            print("이 기준일의 예측이 없습니다.")
        else:
            r = cur["pred_return_pct"].astype(float)
            print("예상 수익률(%) 분포:")
            print(r.describe().round(4).to_string())
            up = int((r > 0).sum())
            print(f"상승 예상 {up}, 하락 예상 {len(cur) - up}, 서로 다른 값 {r.round(4).nunique()}개 (1개면 모든 종목이 같은 값)")
            print("상승확률 분포:", cur["up_prob"].astype(float).describe().round(4)[["min", "50%", "max"]].to_dict())
            cols = ["code", "name", "base_close", "pred_return_pct", "up_prob", "price_low", "price_high"]
            srt = cur.sort_values(["pred_return_pct", "up_prob"], ascending=False)
            print(f"\n예상 수익률 상위 {args.top}:\n{srt[cols].head(args.top).to_string(index=False)}")
            print(f"\n예상 수익률 하위 {args.top}:\n{srt[cols].tail(args.top).to_string(index=False)}")
        done = sub[sub["actual_close"].notna() & ~sub["base_date"].astype(str).isin(set(exclude))]
        print(f"\n[적중 기록] 실제값 채운 예측 {len(done)}건(제외한 기준일 빼고)", end="")
        if len(done):
            print(f", 적중률 {done['hit'].astype(float).mean():.1%} (표본이 작으면 의미 없음)")
            print(f"예상 수익률과 실제 수익률의 상관: {done['pred_return_pct'].astype(float).corr(done['actual_return_pct'].astype(float)):.3f}")
        else:
            print(" (대상일 종가 확정 후 갱신하면 채워집니다)")

    f = feats[feats["base_date"] == last]
    print(f"\n[기준일 {last} 점수 분포 ({len(f)}종목)] 한계값(|점수|>=0.999) 비율이 높으면 상수 조정이 필요하다는 신호")
    rows = []
    for c in FEATURE_COLUMNS:
        x = f[c].astype(float)
        rows.append({"점수": c, "평균": x.mean(), "표준편차": x.std(), "최소": x.min(), "최대": x.max(),
                     "한계값 비율": (x.abs() >= 0.999).mean(), "비어 있음": int(x.isna().sum())})
    print(pd.DataFrame(rows).round(4).to_string(index=False))

    both = preds[preds["actual_close"].notna() & ~preds["base_date"].astype(str).isin(set(exclude))]
    if both["version"].nunique() > 1:
        print("\n[같은 날짜끼리 모델 비교] 실제값이 채워진 예측 기준")
        print(both.groupby("version").agg(건수=("code", "count"), 적중률=("hit", lambda x: float(x.astype(float).mean()))).round(4).to_string())

    diag = score_diagnostics(feats, preds, FEATURE_COLUMNS, exclude)
    if not diag.empty:
        print(f"\n[점수 8개 쓸모 점검] 날짜 {int(diag['날짜수'].max())}개 기준(제외한 기준일 빼고). 아래 숫자는 날짜가 적으면 우연일 수 있습니다.")
        print("순위상관(IC): 같은 날 종목끼리 점수 순위와 실제 수익률 순위의 상관. 0 근처면 '어느 종목이 더 오를지' 정보가 없음, 0.05 이상이 꾸준하면 쓸만한 신호")
        print(diag.round(3).to_string(index=False))
        dl = date_level_check(feats, preds, FEATURE_COLUMNS, exclude)
        print("\n[날짜 단위 점검] 같은 날 값이 같은 점수(미국·시장)는 종목 순위 대신 '그날 시장 방향'을 맞히는지만 볼 수 있습니다")
        print(dl.round(3).to_string(index=False))

    dup = preds.duplicated(["code", "base_date", "version"]).sum()
    print(f"\n[점검] 중복 예측 {dup}건(0이어야 함), 점수가 비어 있는 행 {int(f[FEATURE_COLUMNS].isna().any(axis=1).sum())}개")


if __name__ == "__main__":
    main()
