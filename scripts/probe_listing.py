"""종목 목록 호출 점검: 어느 StockListing 호출이 되고 안 되는지 하나씩 한 번만 시도해 본다(재시도 없음).

실행: python -m scripts.probe_listing
KRX 목록이 404일 때, 시장별(KOSPI, KOSDAQ) 호출은 되는지 확인하려고 만들었다. 데이터베이스는 건드리지 않는다.
"""
from __future__ import annotations

import time

from app.collectors.common import load_fdr

KEYS = ["KRX", "KOSPI", "KOSDAQ", "KRX-DESC", "ETF/KR", "KRX-DELISTING"]


def main() -> None:
    fdr = load_fdr()
    print("FinanceDataReader 버전:", getattr(fdr, "__version__", "알 수 없음"))
    print()
    for key in KEYS:
        t0 = time.time()
        try:
            df = fdr.StockListing(key)
        except Exception as exc:  # noqa: BLE001
            print(f"[실패] {key:<14} {type(exc).__name__}: {str(exc)[:120]}  ({time.time() - t0:.1f}초)")
            continue
        cols = list(df.columns)
        print(f"[성공] {key:<14} {len(df)}행, 컬럼 {cols[:12]}{' ...' if len(cols) > 12 else ''}  ({time.time() - t0:.1f}초)")
        time.sleep(1)


if __name__ == "__main__":
    main()
