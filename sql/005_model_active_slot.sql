-- 005: "활성 모델은 하나"를 DB가 막도록 active_slot 열, UNIQUE, CHECK를 추가한다(이미 001로 표를 만든 DB용).
-- 새로 만드는 DB는 001에 이미 들어 있으므로 실행하지 않는다. 한 번만 실행한다.
-- 먼저 활성 모델이 몇 개인지 확인한다. 0개 또는 1개여야 한다(2개 이상이면 아래 UNIQUE 추가가 실패한다).
--   SELECT version, is_active FROM model_versions;

ALTER TABLE model_versions
  ADD COLUMN active_slot TINYINT NULL
    COMMENT '활성이면 1, 아니면 NULL. UNIQUE라서 활성 모델이 둘이 될 수 없음';

-- 기존 활성 모델에 1을 채운다(활성이 아니면 NULL로 둔다).
UPDATE model_versions SET active_slot = 1 WHERE is_active = 1;

ALTER TABLE model_versions
  ADD UNIQUE KEY uq_model_active_slot (active_slot),
  ADD CONSTRAINT ck_model_active_consistent CHECK (
    (is_active = 1 AND active_slot IS NOT NULL AND active_slot = 1) OR (is_active = 0 AND active_slot IS NULL));
