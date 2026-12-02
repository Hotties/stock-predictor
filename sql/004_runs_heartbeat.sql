-- 004: pipeline_runs에 heartbeat_at(마지막 생존 시각) 열을 추가한다(이미 001로 표를 만든 DB용).
-- 새로 만드는 DB는 001에 이미 들어 있으므로 실행하지 않는다. 한 번만 실행한다.
-- 기존 기록은 NULL로 두면 된다(NULL이면 started_at을 쓴다).

ALTER TABLE pipeline_runs
  ADD COLUMN heartbeat_at DATETIME NULL
    COMMENT '실행 중인 작업이 주기적으로 갱신하는 마지막 생존 시각. NULL이면 started_at을 씀';
