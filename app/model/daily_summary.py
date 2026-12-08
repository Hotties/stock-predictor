"""예측 기록을 날짜 단위로 요약한다(DB를 모르는 순수 pandas 함수).

같은 날의 종목들은 같은 시장 움직임을 공유하므로, 종목 수(예: 105)가 아니라 **날짜 수**가 실질 표본이다.
그래서 날짜별 적중과 "항상 상승" 기준선을 같이 보여 주고, 확정 전 종가가 섞였던 기준일은 제외해 비교할 수 있게 한다.
"""
from __future__ import annotations

from typing import Iterable

import pandas as pd

# 2026-12-02에 발견한 사고: 저녁에 받은 확정 전 종가로 점수·정산이 계산된 기준일(정산은 고쳤지만 입력 점수는 당시 값)
CONTAMINATED_BASE_DATES = ("2026-11-30", "2026-12-01", "2026-12-03")


def summarize_days(preds: pd.DataFrame, exclude_base: Iterable[str] = ()) -> dict:
    """정산된 예측만으로 날짜별·모델별 적중을 요약한다.

    반환: {"by_day": 기준일별 표(제외 여부 포함), "overall": 제외 후 모델별 합계, "excluded": 제외한 기준일 목록}
    """
    excluded = {str(d) for d in exclude_base}
    s = preds[preds["actual_close"].notna()].copy()
    if s.empty:
        return {"by_day": pd.DataFrame(), "overall": pd.DataFrame(), "excluded": sorted(excluded)}
    s["hit_f"] = s["hit"].fillna(False).astype(float)
    s["up_f"] = (s["actual_return_pct"].astype(float) > 0).astype(float)
    s["base_key"] = s["base_date"].astype(str)
    s["used"] = ~s["base_key"].isin(excluded)

    rows = []
    for (base, target), g in s.groupby(["base_key", "target_date"]):
        row = {"base_date": base, "target_date": str(target), "종목수": int(g["code"].nunique()),
               "실제 상승 비율": float(g.drop_duplicates("code")["up_f"].mean()), "제외": base in excluded}
        for ver, gv in g.groupby("version"):
            row[f"{ver} 적중률"] = float(gv["hit_f"].mean())
        rows.append(row)
    by_day = pd.DataFrame(rows).sort_values("base_date").reset_index(drop=True)

    used = s[s["used"]]
    overall = pd.DataFrame()
    if not used.empty:
        overall = used.groupby("version").agg(
            날짜수=("base_key", "nunique"), 건수=("code", "count"), 적중률=("hit_f", "mean"), 항상상승_기준선=("up_f", "mean"))
    return {"by_day": by_day, "overall": overall, "excluded": sorted(excluded)}
