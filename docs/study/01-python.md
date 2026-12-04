# 01. 파이썬 문법

이 프로젝트 코드를 읽고 쓰는 데 필요한 파이썬 문법을 실제 코드로 정리합니다.

## 타입 힌트

**개념**: 변수나 함수의 값이 어떤 종류인지 적어 두는 표시입니다. 실행에는 영향이 없고, 읽는 사람과 편집기를 돕습니다.

```python
# app/db/repo.py
def get_prediction(session: Session, code: str, base_date: date, version: str) -> Prediction | None:
```

- `X | None`은 "X이거나 없음(None)"입니다. 반환값이 없을 수 있음을 호출하는 쪽에 알려 줍니다.
- `list[str]`, `dict[str, threading.Lock]`, `tuple[np.ndarray, float]`처럼 안에 든 종류도 적습니다.
- 파일 맨 위의 `from __future__ import annotations`는 힌트를 문자열처럼 늦게 해석하게 해서, 아직 정의되지 않은 클래스 이름을 힌트에 써도 되게 합니다.

**헷갈리기 쉬운 점**: 힌트가 틀려도 실행은 됩니다. 검사해 주는 도구(mypy 등)를 따로 돌려야 잡힙니다.

## dataclass와 frozen

**개념**: 값을 담는 클래스를 짧게 만드는 장치입니다. `frozen=True`면 만든 뒤 값을 바꿀 수 없습니다.

```python
# app/features/builder.py
@dataclass(frozen=True)
class FeatureRow:
    base_date: date
    target_date: date
    scores: dict

    @property
    def missing(self) -> list[str]:
        return [k for k, v in self.scores.items() if v is None]
```

- `@property`는 괄호 없이 `row.missing`처럼 값처럼 읽게 해 줍니다.
- 한 번 계산한 점수 묶음이 몰래 바뀌지 않게 하려고 `frozen`을 썼습니다.

**헷갈리기 쉬운 점**: frozen이어도 안에 든 `dict`는 바꿀 수 있습니다. 막는 것은 필드 자체를 다른 값으로 바꾸는 일뿐입니다.

## with와 컨텍스트 매니저

**개념**: "시작할 때 준비하고, 끝나면(오류가 나도) 반드시 정리"하는 구문입니다.

```python
# app/db/connection.py
@contextmanager
def session_scope(factory):
    session = factory()
    try:
        yield session          # with 블록의 코드가 여기서 실행됨
        session.commit()       # 오류 없이 끝나면 확정
    except Exception:
        session.rollback()     # 오류가 나면 되돌림
        raise                  # 오류는 다시 던져 위에서도 알게 함
    finally:
        session.close()        # 항상 닫음
```

- `yield` 앞은 들어갈 때, 뒤는 나올 때 실행됩니다. `try/finally`가 "반드시"를 보장합니다.
- `job_lock`은 `yield acquired`로 잠금을 얻었는지 True/False를 `with` 안으로 넘깁니다.

**헷갈리기 쉬운 점**: `except Exception:` 안에서 `raise`를 빼면 오류를 삼켜 버립니다. 되돌리기만 하고 오류는 그대로 전달하는 것이 보통입니다.

## 컴프리헨션

**개념**: 반복해서 리스트·딕셔너리를 만드는 한 줄 문법입니다.

```python
scores = {c: (None if pd.isna(row[c]) else float(row[c])) for c in FEATURE_COLUMNS}   # dict
missing = [k for k, v in scores.items() if v is None]                                   # list
```

- 안에 `if`를 붙여 거를 수 있고, 값 쪽에는 `A if 조건 else B`를 쓸 수 있습니다.

## 언패킹과 별표

```python
w, b = fit_ridge(Xf, yf, alpha)                               # 튜플로 돌려받은 값을 나눠 받기
for c, v in zip(cols, w): ...                                 # 두 목록을 짝지어 돌기
for key in ("code", "base_date", "version", *COLS[:3]): ...   # 목록을 펼쳐서 이어 붙이기
```

- `*목록`은 안의 원소를 펼칩니다. `COLS[:3]`은 앞 세 개(슬라이싱)입니다.

## 키워드 전용 인자

```python
def get_unsettled_predictions(session, *, target_up_to, code=None): ...
get_unsettled_predictions(session, target_up_to=d)     # 이름을 붙여 불러야 함
```

- 인자 목록의 `*` 뒤는 반드시 `이름=값`으로만 줄 수 있습니다. 날짜·코드처럼 같은 종류 값이 여러 개일 때 순서를 헷갈리는 사고를 막습니다.

## None, NaN, 0은 다릅니다

| 값 | 뜻 | 확인 방법 |
| --- | --- | --- |
| `None` | 값이 없음(파이썬) | `x is None` |
| `NaN` | 계산할 수 없음(숫자 자료형, pandas) | `pd.isna(x)`, `math.isnan(x)` |
| `0` | 값이 0 | `x == 0` |

**헷갈리기 쉬운 점**: `NaN == NaN`은 거짓입니다. 그래서 `x == float("nan")`으로 확인하면 안 되고 `pd.isna`를 씁니다. DB에 넣을 때는 NaN을 `None`(NULL)으로 바꿉니다(`repo._clean`).

## 딕셔너리 도우미

```python
_job_locks.setdefault(name, threading.Lock())   # 없으면 넣고, 있으면 있던 것을 돌려줌
data.setdefault(c, None)                        # 빠진 키를 기본값으로 채움
out.update({...})                               # 여러 키를 덮어씀
max(base_rates, key=lambda k: base_rates[k])    # 값이 가장 큰 키 찾기 (lambda = 이름 없는 작은 함수)
```

## 문자열 서식(f-string)

```python
f"{m['hit_rate']:.1%}"      # 0.5596 → 55.9%     (.1% = 퍼센트, 소수 1자리)
f"{edge * 100:+.2f}%p"      # 부호 표시 +7.84     (+ = 부호 항상, .2f = 소수 2자리)
f"{summary['n']:,}"         # 26372 → 26,372      (, = 천 단위 쉼표)
f"{name:<14}{value:>8}"     # 왼쪽 정렬 14칸, 오른쪽 정렬 8칸 (표 모양 출력)
```

## 모듈, 패키지, 실행 방법

- 폴더에 `__init__.py`가 있으면 패키지입니다. `from ..settings import X`의 `..`은 한 단계 위 패키지를 뜻합니다(상대 경로 import).
- 상대 import를 쓰는 파일은 `python app/jobs/run_refresh.py`가 아니라 **`python -m app.jobs.run_refresh`**로 실행해야 합니다. `-m`은 "프로젝트 루트에서 패키지로 실행"이라는 뜻입니다.
- 테스트도 같은 이유로 `python -m unittest discover -s tests -t . -v`처럼 `-t .`(최상위 폴더)를 줍니다.

## 스레드 기초

```python
lock = threading.Lock()
got = lock.acquire(blocking=False)   # 기다리지 않고 시도: 얻으면 True
...
lock.release()                        # 얻었을 때만 해제

ThreadPoolExecutor(max_workers=2).submit(func, arg)   # 함수를 다른 스레드에서 실행
```

- **스레드**는 한 프로그램 안에서 동시에 도는 작업 줄기입니다. 같은 메모리를 함께 쓰기 때문에 겹쳐 쓰는 사고를 막는 **잠금**이 필요합니다.
- `threading.Lock`은 **한 프로세스 안에서만** 유효합니다. 프로그램을 두 개 띄우면 서로의 잠금을 모릅니다(→ [02 노트](02-code-patterns.md) 선점 패턴).

## 앞으로 배울 것

- 비동기(`async`/`await`)와 스레드의 차이(FastAPI가 쓰는 방식)
- 로깅(`logging`)과 `print`의 차이
- 타입 검사 도구(mypy)

## 기록

| 날짜 | 추가한 내용 |
| --- | --- |
| 2026-11-30 | 처음 작성: 타입 힌트, dataclass, with, 컴프리헨션, 언패킹, None/NaN, f-string, 모듈 실행, 스레드 |
