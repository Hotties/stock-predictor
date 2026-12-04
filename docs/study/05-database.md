# 05. 데이터베이스

MariaDB와 SQLAlchemy를 쓰면서 부딪힌 개념을 정리합니다. 표 정의는 [08-database.md](../08-database.md), 코드는 `app/db/`를 봅니다.

## 키와 제약

| 개념 | 뜻 | 이 프로젝트의 예 |
| --- | --- | --- |
| 기본키(PK) | 행 하나를 구분하는 값. 중복·NULL 불가 | 표마다 `id` 또는 종목 코드 |
| 유일 제약(UNIQUE) | 이 열(조합)은 겹치면 안 됨 | 예측: `(code, base_date, version)` |
| 외래키(FK) | 다른 표의 행을 가리킴. 없는 대상을 가리키지 못하게 함 | 예측 → 종목 |
| 인덱스 | 찾기를 빠르게 하는 색인. 쓰기는 약간 느려짐 | 종목+날짜로 조회하는 열 |
| CHECK | 값의 범위를 DB가 검사 | 점수 -1~1, 확률 0~1, 가격 범위, 날짜 순서 등(`sql/003`) |

- **유일 제약이 중복 방지의 마지막 방어선**입니다. 코드에서 아무리 확인해도 동시에 두 요청이 오면 뚫릴 수 있지만, DB의 유일 제약은 뚫리지 않습니다. 중복 예측 0건은 이 제약과 upsert 덕분입니다.
- "활성 모델은 하나"도 DB가 지킵니다(아래 "NULL을 쓰는 유일 열" 참고). 여러 표에 걸친 규칙(예: 예측에 쓰인 모델의 가중치가 있는가)은 아직 코드로만 지킵니다.

### CHECK 제약

**개념**: 한 행의 값이 지켜야 할 규칙을 DB가 삽입·수정 때마다 검사합니다. 어기면 쓰기가 거부됩니다(`IntegrityError`).

```sql
CONSTRAINT ck_pred_price_range CHECK (price_low <= price_high),
CONSTRAINT ck_pred_up_prob     CHECK (up_prob BETWEEN 0 AND 1)
```

- 코드가 이미 검사하는 것을 DB에서 또 막는 이유는 **코드를 거치지 않는 쓰기**(수동 SQL, 나중에 만들 다른 프로그램, 코드의 버그)도 막기 위해서입니다. 잘못된 값이 한 번 들어가면 점수·학습·통계가 전부 조용히 오염됩니다.
- **헷갈리기 쉬운 점 ①: NULL은 통과합니다.** 식이 거짓이 아니라 "알 수 없음(NULL)"이면 CHECK는 통과로 칩니다. `volume >= 0`은 `volume`이 NULL이어도 통과합니다. NULL을 막으려면 `IS NOT NULL`을 식에 명시해야 합니다(`pipeline_runs`의 규칙이 그 예).
- **헷갈리기 쉬운 점 ②: 기존 데이터가 규칙을 어기면 추가가 실패합니다.** 그래서 적용 전에 위반 행을 세는 점검 쿼리(`sql/003a_check_precheck.sql`)를 먼저 돌립니다.
- **헷갈리기 쉬운 점 ③: 너무 엄격한 규칙은 정상 데이터를 막습니다.** 거래정지일에는 시가·고가·저가가 0으로 오기도 해서 `open/high/low`에는 제약을 걸지 않았습니다. 종가가 0 이하인 행만 오류로 봅니다. 규칙은 "이것이 어기면 확실히 잘못된 값"일 때만 겁니다.
- **지원 버전**: MariaDB 10.2.1 이상(MySQL은 8.0.16 이상)에서 실제로 검사합니다. 더 낮은 버전은 문법만 받고 무시합니다.
- 이 프로젝트에서 한 번 쓴 묘수: `status = 'running'`이면 `active_job = job`, 아니면 NULL이어야 한다는 규칙을 CHECK로 걸어서, 끝난 작업의 `active_job`을 비우지 않아 영영 막히는 실수를 DB가 막습니다.

## upsert

**개념**: 있으면 갱신, 없으면 삽입을 한 번에 하는 쓰기입니다.

```sql
-- MariaDB
INSERT INTO prediction (...) VALUES (...)
ON DUPLICATE KEY UPDATE pred_pct = VALUES(pred_pct), ...;
-- SQLite (테스트용)
INSERT INTO prediction (...) VALUES (...)
ON CONFLICT (code, base_date, version) DO UPDATE SET pred_pct = excluded.pred_pct, ...;
```

- 같은 일을 하지만 **문법이 DB마다 다릅니다.** 그래서 `repo._upsert`가 방언을 나눠 처리합니다.
- 갱신할 열을 직접 고릅니다. 이미 채워진 실제값(`actual_close` 등)을 예측 재실행이 지우지 않게 하려는 것입니다.
- **헷갈리기 쉬운 점**: 유일 키가 없으면 "충돌"이 일어나지 않아서 upsert가 그냥 삽입만 반복합니다. 유일 제약과 한 세트입니다.

## 트랜잭션

**개념**: 여러 쓰기를 "전부 성공하거나 전부 취소"로 묶는 단위입니다.

```python
with session_scope(factory) as session:
    repo.upsert_prices(session, ...)
    repo.upsert_scores(session, ...)
# 블록이 끝나면 commit, 오류가 나면 rollback
```

- 종목 하나를 한 트랜잭션으로 묶어서, 중간 실패 시 반쪽짜리 데이터가 남지 않습니다.
- 반대로 너무 크게 묶으면 한 종목의 실패가 전체를 취소하고 잠금이 오래 유지됩니다. 크기는 "실패해도 되돌릴 단위"로 정합니다.

## ORM과 SQL

- **ORM(SQLAlchemy)**: 표를 파이썬 클래스로 다룹니다. 단순 조회·삽입에서 편하고, DB 종류를 어느 정도 가려 줍니다.
- 한계: 복잡한 집계나 DB 전용 기능(`ON DUPLICATE KEY`, `GET_LOCK`)은 SQL이 더 분명합니다. 이 프로젝트는 단순한 곳은 ORM, DB 고유 기능은 SQL 조각을 섞어 씁니다.
- **세션**: 변경 사항을 모아 두었다가 `commit` 때 한 번에 DB에 보내는 작업 공간입니다. 사용 후 반드시 닫아야 하므로 `with`로 묶습니다.

## DDL(표 만들기)과 IF NOT EXISTS

- `CREATE TABLE IF NOT EXISTS`는 이미 있으면 넘어갑니다. 스크립트를 몇 번 실행해도 안전합니다(멱등).
- **한계**: 표가 이미 있으면 **열 변경은 반영되지 않습니다.** 열을 추가하려면 `ALTER TABLE`이 필요합니다(마이그레이션 문제, 아직 도구 없음).

## 자료형

- **DECIMAL vs float**: 돈처럼 소수 오차가 문제인 값은 DECIMAL, 계산용 비율은 float. 가격은 정수 원 단위라 큰 문제는 없지만, float 비교는 `==` 대신 허용 오차를 둡니다(액면분할 판정의 `max(0.01, |b|*1e-4)`).
- **NULL**: "값 없음". `NULL = NULL`은 참이 아니라 **알 수 없음**입니다. `WHERE col = NULL`이 아니라 `WHERE col IS NULL`을 씁니다. 파이썬 `None`이 NULL로 저장됩니다.
- **문자셋 utf8mb4**: 한글·이모지를 온전히 저장하려면 `utf8`(3바이트)이 아니라 `utf8mb4`를 씁니다.

## 날짜와 시간대

- DB에는 날짜(date)와 시각(datetime)을 구분해 저장합니다. 기준일, 대상일은 date, 실행 시각은 datetime.
- 시각은 **한국 시간(KST)으로 통일**하고 시간대 정보 없는 값으로 저장합니다(`clock.now_kst_naive`). 서버가 어느 나라에 있어도 같은 결과가 나옵니다.

## 잠금과 "하나만 실행"

처음 선점은 "확인 후 기록"이라 경쟁 상태가 있었습니다([02 노트](02-code-patterns.md)). DB가 한 번에 처리하는 방법 후보를 비교했고, 이 프로젝트는 **유일 제약 삽입**을 골랐습니다.

| 방법 | 동작 | 장단점 |
| --- | --- | --- |
| 유일 제약 삽입 | `running` 행을 삽입, 중복이면 실패 | 단순하고 DB가 보장. 오래된 행 정리가 필요 |
| `GET_LOCK(name, 0)` | 이름 있는 잠금. 연결이 끊기면 자동 해제 | 죽은 프로세스의 잠금이 남지 않음. MariaDB 전용 |
| `SELECT … FOR UPDATE` | 읽은 행을 다른 트랜잭션이 못 바꾸게 잠금 | 행이 있어야 잠글 수 있음 |

선택 기준은 "프로세스가 갑자기 죽었을 때 잠금이 스스로 풀리는가"와 "SQLite 테스트와 같은 코드로 검증되는가"였습니다. `GET_LOCK`은 앞쪽에 강하지만 MariaDB 전용이라 테스트 환경(SQLite)에서 같은 코드를 검증할 수 없어 뺐습니다. 유일 제약은 두 DB가 모두 지원합니다. 대신 죽은 프로세스의 `running` 기록은 시간 제한(6시간)으로 정리합니다.

### 시간 열 하나로 "살아 있음" 표현: COALESCE

하트비트 열(`heartbeat_at`)을 나중에 추가해서 옛 행은 NULL입니다. 조회에서 `COALESCE(heartbeat_at, started_at)`을 쓰면 "첫 번째가 NULL이면 두 번째를 쓴다"가 되어, 옛 행도 시작 시각으로 판단합니다. 열을 추가할 때 옛 행을 전부 채우는 UPDATE를 하지 않아도 되는 방법입니다.

### 부분 유일 키 대신 "NULL을 쓰는 유일 열"

"running인 행 중에서만 job이 유일해야 한다"는 부분(조건부) 유일 인덱스가 필요하지만 MariaDB는 지원하지 않습니다. 대신 `active_job` 열을 만들어 **running일 때만 값을 넣고 끝나면 NULL**로 비웁니다. 유일 제약은 NULL끼리는 충돌로 보지 않으므로(`NULL`은 "알 수 없음"이라 서로 같다고 할 수 없음) 끝난 기록은 몇 개든 쌓이고, 실행 중인 같은 이름은 하나만 가능합니다.

```sql
-- 이미 만들어진 DB에는 sql/002_runs_active_job.sql 실행
ALTER TABLE pipeline_runs ADD COLUMN active_job VARCHAR(30) NULL,
                          ADD UNIQUE KEY uq_runs_active_job (active_job);
```

**헷갈리기 쉬운 점**: `finish_run`과 `close_stale_runs`에서 `active_job`을 NULL로 비우는 것을 잊으면 그 작업은 영원히 시작되지 않습니다. 이 일치는 CHECK 제약(`ck_runs_active_consistent`)이 DB에서 지켜 줍니다.

**같은 방법을 "활성 모델 하나"에도 썼습니다(2026-12-02).** `model_versions`에 `active_slot`(활성이면 1, 아니면 NULL)을 두고 UNIQUE를 걸었습니다. `is_active`를 NULL 가능한 열로 바꾸지 않고 열을 따로 둔 이유는, 코드가 `is_active`를 참/거짓으로 널리 쓰고 있어서 의미를 바꾸면 영향이 크기 때문입니다. 대신 두 열이 어긋나지 않게 CHECK로 묶었습니다.

```sql
UNIQUE KEY uq_model_active_slot (active_slot),
CONSTRAINT ck_model_active_consistent CHECK (
  (is_active = 1 AND active_slot IS NOT NULL AND active_slot = 1) OR (is_active = 0 AND active_slot IS NULL))
```

**실제로 한 실수(2026-12-02)**: 처음에는 `active_slot IS NOT NULL`을 빼고 `(is_active = 1 AND active_slot = 1) OR (...)`로 썼습니다. `is_active = 1`, `active_slot = NULL`인 행을 계산하면 `1 AND NULL`은 NULL, `OR` 뒤쪽은 거짓이라 전체가 `NULL OR 거짓 = NULL`이 되고, CHECK는 NULL을 통과시켜 **막아야 할 행이 들어갔습니다.** 테스트(`test_only_one_active_model`)가 잡았고, `IS NOT NULL`을 명시해서 고쳤습니다. 이미 옛 식으로 DB에 적용한 경우를 위해 `sql/006`을 두었습니다.

- **교훈**: CHECK에서 `AND`/`OR`로 묶은 식은 열이 NULL일 수 있으면 **세 값(참, 거짓, NULL)**으로 계산됩니다. `NULL AND 참 = NULL`, `NULL OR 거짓 = NULL`이고, 거짓과 `AND`하면 `거짓 AND NULL = 거짓`입니다. NULL이 올 수 있는 열이 있으면 `IS NULL` / `IS NOT NULL`로 경우를 명시적으로 닫아야 합니다.
- **교훈**: "이 행은 반드시 거부돼야 한다"는 테스트(거부 테스트)를 꼭 써야 합니다. 허용되는 값만 넣어 보면 이 실수는 드러나지 않습니다.

- 활성을 옮길 때는 **해제를 먼저, 지정을 나중에** 합니다(`activate_model`). 순서가 반대면 잠깐 둘이 1이 되어 UNIQUE에 걸립니다.
- 같은 정보를 두 열에 두면 어긋날 위험이 생기고, 그것을 CHECK로 막는 구조입니다. 열이 늘어나는 대신 DB가 규칙을 직접 지킨다는 거래입니다.

## 백업

- `mysqldump`로 데이터를 파일로 내려받습니다. 데이터가 사라졌을 때 복원할 수 있는 유일한 길이라 정기 실행이 필요합니다(아직 자동화 없음, [08 노트](08-ops-and-git.md)).

## 앞으로 배울 것

- `GET_LOCK`, `FOR UPDATE`, 격리 수준(트랜잭션끼리 서로 보이는 범위): 이번에는 쓰지 않고 비교만 함
- "활성 모델 하나"를 DB로 강제하는 방법(생성 열 + 유일 키, 또는 `active_flag` NULL 묘수)
- 마이그레이션 도구(Alembic)
- 실행 계획(`EXPLAIN`)으로 느린 조회 찾기

## 기록

| 날짜 | 추가한 내용 |
| --- | --- |
| 2026-12-02 | CHECK의 NULL 함정 실수와 수정(`IS NOT NULL` 명시, 마이그레이션 006), 거부 테스트의 중요성 |
| 2026-12-02 | "활성 모델 하나"를 `active_slot` 유일 키 + CHECK로 DB에 강제(마이그레이션 005) |
| 2026-12-01 | `heartbeat_at` 열 추가(마이그레이션 004), COALESCE로 옛 행 대체 |
| 2026-12-01 | CHECK 제약: NULL 통과 규칙, 기존 데이터 점검, 너무 엄격한 규칙의 위험 |
| 2026-12-01 | 잠금: 유일 제약 + NULL 열로 "실행 중 하나만" 구현, 마이그레이션(002) |
| 2026-11-30 | 처음 작성: 키·제약, upsert, 트랜잭션, ORM, DDL, 자료형, 시간대, 잠금 후보, 백업 |
