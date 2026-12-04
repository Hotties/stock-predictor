"""종가 확정 시각 측정: 같은 종목의 최근 일봉 종가를 정해진 간격으로 반복해서 받아 CSV에 쌓는다.

실행 예(장 마감 뒤 터미널을 열어 두고 돌린다. 데이터베이스는 건드리지 않는다):
  python -m scripts.probe_close_time --every 10 --until 20:40
결과: reports/close_probe.csv (시각, 종목, 날짜, 종가, 거래량). 종가가 언제부터 더 바뀌지 않는지 보려는 것이다.
옵션: --codes 005930,000660,035420  --every 분 간격  --until HH:MM  --out 파일
"""
from __future__ import annotations

import argparse
import csv
import time
from datetime import datetime, timedelta
from pathlib import Path

from app import clock
from app.collectors.common import load_fdr

DEFAULT_CODES = "005930,000660,035420"


def fetch_recent(fdr, code: str, days: int = 5) -> list[tuple[str, float, float]]:
    end = clock.now_kst_naive().date()
    df = fdr.DataReader(code, (end - timedelta(days=days + 4)).isoformat(), end.isoformat())
    rows = []
    for ts, r in df.tail(days).iterrows():
        rows.append((ts.date().isoformat(), float(r["Close"]), float(r.get("Volume", 0.0))))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--codes", default=DEFAULT_CODES)
    ap.add_argument("--every", type=float, default=10.0, help="간격(분)")
    ap.add_argument("--until", default="20:40", help="이 시각(HH:MM, 한국 시간)까지 반복")
    ap.add_argument("--out", default="reports/close_probe.csv")
    args = ap.parse_args()

    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    hh, mm = (int(x) for x in args.until.split(":"))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new_file = not out.exists()
    fdr = load_fdr()
    last: dict[tuple[str, str], float] = {}
    with open(out, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["조회시각", "종목", "일봉날짜", "종가", "거래량"])
        while True:
            now = clock.now_kst_naive()
            for code in codes:
                try:
                    rows = fetch_recent(fdr, code)
                except Exception as exc:  # noqa: BLE001
                    print(f"{now:%H:%M:%S} {code} 실패 {type(exc).__name__}: {str(exc)[:80]}")
                    continue
                for d, close, vol in rows:
                    w.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), code, d, close, vol])
                    key = (code, d)
                    mark = "" if key not in last or last[key] == close else f"  <- 바뀜 ({last[key]:g} -> {close:g})"
                    last[key] = close
                    if mark:
                        print(f"{now:%H:%M:%S} {code} {d} 종가 {close:g}{mark}")
                time.sleep(1)
            f.flush()
            print(f"{now:%H:%M:%S} 기록함({len(codes)}종목)")
            if clock.now_kst_naive().replace(second=0, microsecond=0) >= now.replace(hour=hh, minute=mm, second=0, microsecond=0):
                break
            time.sleep(args.every * 60)


if __name__ == "__main__":
    main()
