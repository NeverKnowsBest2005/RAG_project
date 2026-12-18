-- 成员四：skill_loads / npc_interactions / npc_gaps（MySQL 8）
-- 已并入根项目 schema v8：
--   新库由 deploy/mysql/init/01_schema.sql 与 backend/app/db_mysql.py 的 init_db 创建；
--   老库由 backend/app/db_mysql.py 的 _migrate_8 升级。
-- 本文件保留为成员四表的独立建表参考，字段与 backend/app/db.py 的 SQLite 表一致。

CREATE TABLE IF NOT EXISTS skill_loads (
  load_id       VARCHAR(64) PRIMARY KEY,
  session_id    VARCHAR(64) NOT NULL DEFAULT '',
  user_id       VARCHAR(64) NOT NULL DEFAULT '',
  skill_name    VARCHAR(128) NOT NULL,
  skill_version VARCHAR(32) NOT NULL DEFAULT '',
  status        VARCHAR(32) NOT NULL DEFAULT 'loaded',
  score         DOUBLE NOT NULL DEFAULT 0,
  tokens        INT NOT NULL DEFAULT 0,
  truncated     TINYINT(1) NOT NULL DEFAULT 0,
  source        VARCHAR(512) NOT NULL DEFAULT '',
  latency_ms    INT NOT NULL DEFAULT 0,
  detail_json   LONGTEXT NULL,
  created_at    DATETIME(6) NOT NULL,
  KEY idx_skill_loads_session (session_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS npc_interactions (
  id           BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  npc_id       VARCHAR(64) NOT NULL,
  session_id   VARCHAR(64) NOT NULL DEFAULT '',
  user_id      VARCHAR(64) NOT NULL DEFAULT '',
  question     TEXT NULL,
  answer       MEDIUMTEXT NULL,
  refs_json    LONGTEXT NULL,
  resolved     TINYINT(1) NOT NULL DEFAULT 0,
  skill_used   VARCHAR(128) NULL,
  ticket_no    VARCHAR(64) NULL,
  satisfaction TINYINT NULL,
  created_at   DATETIME(6) NOT NULL,
  KEY idx_npc_interactions (npc_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS npc_gaps (
  id            BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  npc_id        VARCHAR(64) NOT NULL,
  session_id    VARCHAR(64) NOT NULL DEFAULT '',
  question      TEXT NULL,
  reason        VARCHAR(64) NOT NULL DEFAULT '',
  hit_count     INT NOT NULL DEFAULT 0,
  top_hits_json LONGTEXT NULL,
  created_at    DATETIME(6) NOT NULL,
  KEY idx_npc_gaps_npc (npc_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
