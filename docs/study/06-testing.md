# 06. 테스트

"고쳤는데 다른 곳이 깨지지 않았는가"를 기계가 확인하게 하는 방법입니다. 코드는 `tests/`에 있습니다.

## unittest 기본

```python
import unittest

class TestScore(unittest.TestCase):
    def test_clip(self):
        self.assertEqual(clip(3.0), 1.0)
        self.assertAlmostEqual(calc(), 0.3333, places=4)   # 소수는 == 대신 근사 비교
        with self.assertRaises(ValueError):
            parse("abc")
```

- 클래스 이름은 `Test…`, 메서드는 `test_…`로 시작해야 찾아서 실행합니다.
- 한 테스트는 **한 가지 사실**만 확인합니다. 실패했을 때 이름만 보고 무엇이 깨졌는지 알 수 있게 이름을 구체적으로 짓습니다.

## 실행 명령

```
python -m unittest discover -s tests -t . -v                  # 전체
python -m unittest tests.test_features -v                     # 파일 하나
python -m unittest tests.test_features.ScoreFormulaTest -v           # 클래스 하나
python -m unittest tests.test_features.ScoreFormulaTest.테스트이름    # 테스트 하나
```

- 고친 곳만 돌려 빠르게 확인하고, 커밋 전에는 전체를 돌립니다.
- `-t .`는 프로젝트 루트를 최상위로 알려 줘서 `from app...` import가 되게 합니다([01 노트](01-python.md) 모듈 실행).

## 테스트의 종류

| 종류 | 확인하는 것 | 이 프로젝트의 예 |
| --- | --- | --- |
| 단위 테스트 | 함수 하나의 입력→출력 | 점수 계산, 확률 Φ |
| 손계산 테스트 | 사람이 손으로 계산한 값과 일치 | 작은 표로 이평선 점수 확인 |
| 누수 테스트 | 미래 데이터를 바꿔도 과거 결과가 같은가 | 기준일 이후 가격을 바꿔 점수 비교 |
| 계약 테스트 | 가짜와 진짜 저장소가 같은 규칙을 지키는가 | `tests/backends.py` mixin |
| 통합 테스트 | 여러 층을 이어서 실행 | 서비스 → 저장소 → 가짜 DB |
| 네트워크 테스트 | 실제 외부 서비스 접속 | `STOCK_NETWORK_TESTS=1`일 때만 실행 |

## 손계산 테스트

계산 코드를 계산하는 코드로 검증하면 **같은 실수를 두 번** 합니다. 그래서 작은 입력(5~10행)을 직접 계산한 숫자를 정답으로 박아 둡니다.

```python
# 종가 [10, 11, 12], 이평 2일 → 이격도 (12 - 11.5) / 11.5 = 0.043478...
self.assertAlmostEqual(gap, 0.043478, places=5)
```

## 누수 테스트

```python
# 아이디어
a = build_features(prices, ..., base_date=d)
prices_future_changed = prices.copy()
prices_future_changed.loc[prices.index > d, "close"] *= 100     # 미래를 크게 바꿈
b = build_features(prices_future_changed, ..., base_date=d)
assert a == b                                                    # 같아야 함
```

- 이 테스트가 통과하면 "기준일 이후 데이터를 쓰지 않는다"가 코드가 아니라 **결과로** 증명됩니다. 새 점수를 추가할 때마다 같은 형식으로 하나씩 추가합니다.

## 시간 고정: clock.frozen

```python
with clock.frozen(datetime(2026, 11, 30, 18, 0)):
    ...    # 이 안에서 clock.now_kst_naive()는 항상 이 시각
```

- "오늘"에 따라 결과가 달라지는 코드는 시각을 고정하지 않으면 매일 다른 결과가 나와 테스트가 불안정해집니다. 현재 시각은 `clock.py` 한 곳으로만 읽게 해 두었기 때문에 한 번에 고정됩니다.

## 가짜 저장소와 mixin

- `FakeDb`는 메모리 딕셔너리로 동작하는 가짜입니다. 빠르지만 현실과 다를 수 있습니다.
- `SqliteDb`는 메모리 SQLite를 진짜 저장소 코드로 돌립니다.
- 같은 테스트 내용을 mixin 클래스에 한 번만 쓰고, 두 구현 클래스가 각각 이를 상속해 **같은 테스트가 두 번** 돕니다.

```python
class RepoContract:                     # 테스트 내용
    def test_upsert_keeps_actual(self): ...
class TestFake(RepoContract, unittest.TestCase):    # 가짜로 실행
    def make_db(self): return FakeDb()
class TestSqlite(RepoContract, unittest.TestCase):  # 진짜로 실행
    def make_db(self): return SqliteDb()
```

## 테스트가 주는 것과 못 주는 것

- 주는 것: 고친 뒤 안전하게 확인, 문서가 되는 예제, 리팩터링의 용기.
- 못 주는 것: **통과했다고 맞는 것은 아닙니다.** 테스트가 잘못된 기대를 담고 있으면 틀린 코드도 통과합니다. 특히 실제 MariaDB와 SQLite의 차이, 두 프로세스 동시 실행은 지금 테스트가 잡지 못합니다.
- 오늘의 `m2_check`처럼 **실제 데이터로 한 번 돌려 보는 점검**은 테스트와 별개로 필요합니다.

## 거부 테스트: "막아야 할 것"을 직접 넣어 본다

제약이나 검증은 **허용되는 값**만 넣어서는 확인할 수 없습니다. 반드시 막혀야 하는 값을 넣어 실제로 거부되는지 봅니다(`CheckConstraintTest.rejects`).

2026-12-02에 "활성 모델 하나" CHECK가 `NULL`을 통과시키는 실수를 했는데, 허용 값 테스트는 모두 통과했고 **"활성인데 슬롯이 비어 있는 행"을 넣어 보는 거부 테스트가 실패해서** 잡혔습니다([05 노트](05-database.md)). 새 규칙을 만들면 "정상 1개 + 어기는 경우 여러 개"를 같이 씁니다. 어기는 경우는 경계값과 NULL 조합을 꼭 포함합니다.

## 앞으로 배울 것

- 진짜 동시 실행(스레드·프로세스) 테스트: 지금은 "이미 실행 중이면 두 번째는 막힌다"를 순서대로만 확인함
- 실제 MariaDB를 쓰는 통합 테스트(환경 변수로 켜기)
- 테스트 커버리지 측정, 속성 기반 테스트(hypothesis)

## 기록

| 날짜 | 추가한 내용 |
| --- | --- |
| 2026-12-01 | CHECK 제약 테스트: 규칙을 어긴 입력이 `IntegrityError`로 거부되고, NULL·경계값은 통과하는지 확인 |
| 2026-12-01 | 같은 계약을 가짜 저장소도 지키게 함(`start_run`이 이미 실행 중이면 None), 선점 독점·오래된 기록 정리 테스트 추가 |
| 2026-11-30 | 처음 작성: unittest, 실행 명령, 테스트 종류, 손계산·누수 테스트, 시간 고정, 계약 테스트, 한계 |
