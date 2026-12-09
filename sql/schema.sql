-- 建設業DB のテーブル定義（DuckDB）
-- 方針: すべて法人番号(corp_no, 13桁文字列)で連結する。値は上書きせず、
--       valid_from / valid_to で履歴を残す（valid_to が NULL の行が最新）。
--       どの行も取得元(source)と取得日時(fetched_at)を持つ。

-- 企業マスタ（国税庁 法人番号 全件 約500万社）
CREATE TABLE IF NOT EXISTS company (
    corp_no          VARCHAR NOT NULL,   -- 法人番号
    name             VARCHAR,            -- 商号
    furigana         VARCHAR,
    en_name          VARCHAR,
    kind             VARCHAR,            -- 法人種別コード（301 株式会社, 305 合同会社 など）
    pref_code        VARCHAR,            -- 都道府県コード
    city_code        VARCHAR,            -- 市区町村コード
    pref_name        VARCHAR,
    city_name        VARCHAR,
    street           VARCHAR,
    post_code        VARCHAR,
    assignment_date  DATE,               -- 法人番号指定日（設立日の目安）
    change_date      DATE,               -- 最終変更日
    close_date       DATE,               -- 登記記録の閉鎖日（解散・合併など）
    close_cause      VARCHAR,            -- 01 清算結了, 11 合併, 21 登記官による閉鎖, 31 その他
    successor_corp_no VARCHAR,           -- 合併先の法人番号
    source           VARCHAR NOT NULL,   -- 'nta_zenken_YYYYMMDD' など
    fetched_at       TIMESTAMP NOT NULL,
    valid_from       DATE NOT NULL,
    valid_to         DATE,
    PRIMARY KEY (corp_no, valid_from)
);

-- 業態タグ（1社に複数可）。confidence: 'official'（公的データ由来）/'inferred'（推定）/'manual'
CREATE TABLE IF NOT EXISTS segment (
    corp_no     VARCHAR NOT NULL,
    segment     VARCHAR NOT NULL,   -- construction, super_general, house_maker, subcon, plant, koumuten, consultant ...
    confidence  VARCHAR NOT NULL,
    basis       VARCHAR,            -- 判定の根拠（'edinet_industry=建設業' など）
    source      VARCHAR NOT NULL,
    fetched_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (corp_no, segment, basis)
);

-- 外部IDの対応（EDINETコード・証券コード・建設業許可番号など）
CREATE TABLE IF NOT EXISTS company_id (
    corp_no   VARCHAR NOT NULL,
    id_type   VARCHAR NOT NULL,     -- edinet, sec_code, permit, gbiz ...
    id_value  VARCHAR NOT NULL,
    source    VARCHAR NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (id_type, id_value)
);

-- 建設業許可（許可番号単位、業種ごと）
CREATE TABLE IF NOT EXISTS license (
    permit_no   VARCHAR NOT NULL,   -- 例: 国土交通大臣 特-5 第1234号
    corp_no     VARCHAR,            -- 個人事業主は NULL
    holder_name VARCHAR,
    authority   VARCHAR,            -- 大臣 / 都道府県名
    trade       VARCHAR NOT NULL,   -- 29業種
    grade       VARCHAR,            -- 一般 / 特定
    expires_on  DATE,
    source      VARCHAR NOT NULL,
    fetched_at  TIMESTAMP NOT NULL,
    valid_from  DATE NOT NULL,
    valid_to    DATE,
    PRIMARY KEY (permit_no, trade, valid_from)
);

-- 決算（期 × 指標）。company-analysis の EDINET / SEC 取得結果を取り込む
CREATE TABLE IF NOT EXISTS financials (
    corp_no     VARCHAR NOT NULL,
    period_end  DATE NOT NULL,
    period_type VARCHAR NOT NULL,   -- FY / H1 / Q1..Q3
    metric      VARCHAR NOT NULL,   -- revenue, operating_income, net_income, orders_received, employees ...
    value       DOUBLE,
    unit        VARCHAR,
    doc_id      VARCHAR,            -- EDINET 書類ID（出典）
    filed_on    DATE,
    source      VARCHAR NOT NULL,
    fetched_at  TIMESTAMP NOT NULL,
    PRIMARY KEY (corp_no, period_end, period_type, metric)
);

-- 出来事（ニュース・プレスリリース・処分・倒産・受注・M&A を同じ形で）
CREATE TABLE IF NOT EXISTS event (
    event_id    VARCHAR PRIMARY KEY,   -- URL の正規化ハッシュ
    corp_no     VARCHAR,               -- 名寄せできなければ NULL
    event_type  VARCHAR NOT NULL,      -- news, press, sanction, bankruptcy, order, ma, tech ...
    theme       VARCHAR,               -- super_general, house_maker, subcon, plant, koumuten, craftsman, it_dx, ai, overseas
    occurred_on DATE,
    title       VARCHAR NOT NULL,      -- 見出しのみ（本文は保存しない）
    url         VARCHAR NOT NULL,
    publisher   VARCHAR,
    match_method VARCHAR,              -- corp_no / exact_name / fuzzy / none
    source      VARCHAR NOT NULL,
    fetched_at  TIMESTAMP NOT NULL
);

-- 取得ログ（鮮度と止まったソースの検知）
CREATE TABLE IF NOT EXISTS source_log (
    run_id      VARCHAR NOT NULL,
    source      VARCHAR NOT NULL,
    url         VARCHAR,
    started_at  TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    rows_in     BIGINT,
    rows_new    BIGINT,
    sha256      VARCHAR,
    status      VARCHAR NOT NULL,      -- ok / error / skipped
    message     VARCHAR,
    PRIMARY KEY (run_id, source)
);
