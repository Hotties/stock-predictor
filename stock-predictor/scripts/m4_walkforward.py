"""M4 검증 스크립트: DB의 과거 일봉으로 walk-forward 검증을 돌리고 결과를 보여 준다(DB를 바꾸지 않는다).

실행(프로젝트 폴더, 가상환경 켠 상태, STOCK_DB_PASSWORD 설정):
  python -m scripts.m4_walkforward
  python -m scripts.m4_walkforward --stocks 30     # 시가총액 상위가 아니라 코드순 앞 30종목만(빠른 시험용)

결과는 화면에 출력되고 reports/ 폴더에 m4_walkforward_날짜.json(요약과 폴더별 가중치)과
m4_validation_날짜.csv(검증 구간의 모든 예측)로 저장된다.
같은 검증 행으로 여러 모델을 비교한다: ridge(8개 점수 전부), 미국+시장(3개), 미국만(1개), 종목 점수만(5개), 미국 점수 부호(학습 없음), v0(사람이 정한 초기 가중치).
"""
import argparse
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from app.jobs.context import build_context
from app.model.dataset import load_panel
from app.model.evaluate import evaluate, format_report, paired_diff, should_activate
from app.model.walkforward import WalkForwardParams, fit_final, run_walk_forward

NAMES = {"pred_ridge": "ridge(8개 전부)", "pred_us_market": "미국+시장(3개)", "pred_us_only": "미국만(1개)",
         "pred_stock_only": "종목 점수만(5개)", "pred_us_naive": "미국 부호(학습X)", "pred_v0": "v0(초기값)"}
MODELS = list(NAMES)
PAIRS = [("pred_ridge", "pred_v0"), ("pred_ridge", "pred_us_only"), ("pred_ridge", "pred_us_market"),
         ("pred_us_market", "pred_us_only"), ("pred_us_only", "pred_us_naive"), ("pred_ridge", "pred_stock_only")]


def _plain(o):
    if isinstance(o, (pd.Timestamp, datetime)):
        return o.date().isoformat()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", type=int, default=None, help="앞에서부터 N종목만 사용(시험용)")
    ap.add_argument("--out", default="reports")
    args = ap.parse_args()
    ctx = build_context()
    p = WalkForwardParams()
    with ctx.scope() as s:
        codes = None
        if args.stocks:
            from app.services.refresh import _db
            codes = {x.code for x in _db(ctx.db).list_stocks(s, is_tracked=True, is_active=True)[: args.stocks]}
        panel = load_panel(s, ctx.calendar, ctx.settings, db=ctx.db, codes=codes)
    if panel.empty:
        print("학습용 표가 비었습니다. 먼저 python -m app.jobs.run_seed, run_refresh를 실행하세요.")
        return
    dates = sorted(panel["base_date"].unique())
    print(f"학습용 표: {len(panel):,}행, {panel['code'].nunique()}종목, 기준일 {pd.Timestamp(dates[0]).date()} ~ {pd.Timestamp(dates[-1]).date()} ({len(dates)}일)")
    if len(dates) <= p.train_days:
        print(f"기준일이 {p.train_days}일 이하라 검증 구간이 없습니다.")
        return
    res = run_walk_forward(panel, p)
    pr = res.predictions
    summary = evaluate(pr, MODELS)
    print("\n[전체 검증 구간]\n" + format_report(summary, NAMES))

    print("\n[짝지은 비교] 같은 날짜끼리 뺀 평균 차이. |t|가 2보다 작으면 우연과 구분하기 어렵다")
    print(f"{'비교(앞 - 뒤)':<34}{'적중률 차':>10}{'t':>7}{'MAE 차':>10}{'t':>7}")
    paired = {}
    for a, b in PAIRS:
        r = paired_diff(pr, a, b)
        paired[f"{a} - {b}"] = r
        t = lambda v: "-" if v is None else f"{v:.1f}"
        print(f"{NAMES[a] + ' - ' + NAMES[b]:<34}{r['hit_diff'] * 100:>+9.2f}%p{t(r['hit_diff_t']):>7}{r['mae_diff']:>+10.4f}{t(r['mae_diff_t']):>7}")
    print("  (MAE 차가 음수이면 앞 모델의 오차가 작다)")

    print("\n[폴더(20일)별 적중률] 값이 들쑥날쑥하면 전체 결과도 우연일 수 있다")
    print(f"{'검증 기간':<24}{'alpha배수':>9}{'ridge':>8}{'v0':>8}{'기준선':>8}")
    for info in res.folds:
        part = pr[pr["fold"] == info["fold"]]
        sm = evaluate(part, ["pred_ridge", "pred_v0"])
        print(f"{str(info['val_start'].date()) + ' ~ ' + str(info['val_end'].date()):<24}{info['alpha_multiplier']:>9g}"
              f"{sm['models']['pred_ridge']['hit_rate']:>8.1%}{sm['models']['pred_v0']['hit_rate']:>8.1%}{sm['baselines'][sm['best_baseline']]:>8.1%}")

    print("\n[활성화 조건(설계 5절)]")
    verdicts = {}
    for m in ("pred_ridge", "pred_us_market", "pred_us_only", "pred_v0"):
        ok, reasons = should_activate(summary, m)
        verdicts[m] = {"pass": ok, "reasons": reasons}
        print(f"{NAMES[m]}: {'합격' if ok else '불합격'}")
        for r in reasons:
            print("  -", r)

    final = fit_final(panel, p)
    print(f"\n[최종 가중치 후보] 학습 {final['train_start']} ~ {final['train_end']}, {final['n_train']:,}행, alpha {final['alpha']:.1f}")
    for k, v in final["weights"].items():
        print(f"  {k:<10}{v:>10.4f}")

    out = Path(args.out)
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    (out / f"m4_walkforward_{stamp}.json").write_text(json.dumps(
        {"summary": summary, "paired": paired, "verdicts": verdicts, "final": final, "folds": res.folds}, ensure_ascii=False, indent=2, default=_plain), encoding="utf-8")
    pr.to_csv(out / f"m4_validation_{stamp}.csv", index=False, encoding="utf-8-sig")
    print(f"\n저장: {out / ('m4_walkforward_' + stamp + '.json')}, {out / ('m4_validation_' + stamp + '.csv')}")


if __name__ == "__main__":
    main()
