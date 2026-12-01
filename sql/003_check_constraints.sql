-- 003: 이미 001로 표를 만든 DB에 CHECK 제약을 추가한다. 새로 만드는 DB는 001에 이미 들어 있으므로 실행하지 않는다.
-- 먼저 sql/003a_check_precheck.sql을 실행해 모든 값이 0인지 확인한다. 위반 행이 있으면 아래 ALTER가 해당 문장에서 실패한다.
-- CHECK는 MariaDB 10.2.1 이상(MySQL은 8.0.16 이상)에서 실제로 검사한다. 한 번만 실행한다.

ALTER TABLE prices_daily
  ADD CONSTRAINT ck_prices_close_pos CHECK (close > 0),
  ADD CONSTRAINT ck_prices_volume_nonneg CHECK (volume >= 0);

ALTER TABLE index_daily
  ADD CONSTRAINT ck_index_close_pos CHECK (close > 0);

ALTER TABLE features_daily
  ADD CONSTRAINT ck_features_score_range CHECK (
    ma7_score BETWEEN -1 AND 1 AND ma14_score BETWEEN -1 AND 1 AND ma30_score BETWEEN -1 AND 1
    AND ma120_score BETWEEN -1 AND 1 AND market_score BETWEEN -1 AND 1 AND market5_score BETWEEN -1 AND 1
    AND us_score BETWEEN -1 AND 1 AND volume_score BETWEEN -1 AND 1),
  ADD CONSTRAINT ck_features_dates CHECK (target_date > base_date);

ALTER TABLE model_versions
  ADD CONSTRAINT ck_model_n_days CHECK (n_days > 0),
  ADD CONSTRAINT ck_model_acc_range CHECK (direction_acc BETWEEN 0 AND 1 AND baseline_acc BETWEEN 0 AND 1),
  ADD CONSTRAINT ck_model_train_range CHECK (train_start <= train_end);

ALTER TABLE predictions
  ADD CONSTRAINT ck_pred_base_close CHECK (base_close > 0),
  ADD CONSTRAINT ck_pred_up_prob CHECK (up_prob BETWEEN 0 AND 1),
  ADD CONSTRAINT ck_pred_price_range CHECK (price_low <= price_high),
  ADD CONSTRAINT ck_pred_dates CHECK (target_date > base_date);

ALTER TABLE pipeline_runs
  ADD CONSTRAINT ck_runs_active_consistent CHECK (
    (status = 'running' AND active_job IS NOT NULL AND active_job = job)
    OR (status <> 'running' AND active_job IS NULL));
