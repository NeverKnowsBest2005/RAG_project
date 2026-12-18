-- ============================================================
-- RAG 平台 MySQL 初始化脚本（S2-02）
-- 由 backend/app/db_mysql.py 的 _SCHEMA_STATEMENTS 生成，勿手改；
-- 一致性由 backend/tests/v3/test_s202_db_mysql.py::test_schema_sql_matches_code 守护。
--
-- 挂载方式：
--   docker run -v $PWD/deploy/mysql/init:/docker-entrypoint-initdb.d:ro ...
-- 只在数据卷为空时执行一次；已有库靠 backend 启动时的 init_db() 幂等补齐。
-- ============================================================

SET NAMES utf8mb4;

CREATE TABLE IF NOT EXISTS schema_meta (
        `key`   VARCHAR(64) PRIMARY KEY,
        `value` VARCHAR(255) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS documents (
        doc_id          VARCHAR(64) PRIMARY KEY,
        kb_id           VARCHAR(64) NOT NULL DEFAULT 'default',
        department      VARCHAR(32) NOT NULL DEFAULT 'public',
        doc_name        VARCHAR(255) NOT NULL,
        mime            VARCHAR(128) NOT NULL DEFAULT '',
        size_bytes      BIGINT NOT NULL,
        sha256          CHAR(64) NOT NULL,
        version         INT NOT NULL DEFAULT 1,
        status          VARCHAR(32) NOT NULL,
        chunk_count     INT NOT NULL DEFAULT 0,
        embedding_model VARCHAR(128) NOT NULL DEFAULT '',
        error_code      VARCHAR(64) NULL,
        error_message   VARCHAR(1024) NULL,
        created_at      DATETIME(6) NOT NULL,
        updated_at      DATETIME(6) NOT NULL,
        deleted_at      DATETIME(6) NULL,
        -- 软删唯一索引：MySQL 的唯一索引允许 NULL 重复，
        -- 所以用生成列把“已删除”映射成 NULL，等价于 SQLite 的部分索引。
        sha256_active   VARCHAR(64) GENERATED ALWAYS AS (
            IF(deleted_at IS NULL, sha256, NULL)
        ) VIRTUAL,
        KEY idx_documents_status (status, updated_at),
        KEY idx_documents_dedupe (kb_id, sha256),
        UNIQUE KEY uq_documents_kb_sha_active (kb_id, sha256_active)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS document_versions (
        doc_id      VARCHAR(64) NOT NULL,
        version     INT NOT NULL,
        sha256      CHAR(64) NOT NULL,
        size_bytes  BIGINT NOT NULL,
        chunk_count INT NOT NULL DEFAULT 0,
        status      VARCHAR(32) NOT NULL DEFAULT 'active',
        file_path   VARCHAR(512) NOT NULL,
        created_at  DATETIME(6) NOT NULL,
        PRIMARY KEY (doc_id, version)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS ingest_jobs (
        job_id        VARCHAR(64) PRIMARY KEY,
        doc_id        VARCHAR(64) NOT NULL,
        status        VARCHAR(32) NOT NULL,
        stage         VARCHAR(32) NOT NULL,
        progress      INT NOT NULL DEFAULT 0,
        attempts      INT NOT NULL DEFAULT 0,
        error_code    VARCHAR(64) NULL,
        error_message VARCHAR(1024) NULL,
        created_at    DATETIME(6) NOT NULL,
        updated_at    DATETIME(6) NOT NULL,
        KEY idx_jobs_doc (doc_id, created_at),
        KEY idx_jobs_status (status, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS sessions (
        session_id VARCHAR(64) PRIMARY KEY,
        user_id    VARCHAR(64) NOT NULL,
        title      VARCHAR(255) NOT NULL DEFAULT '',
        status     VARCHAR(32) NOT NULL DEFAULT 'active',
        created_at DATETIME(6) NOT NULL,
        updated_at DATETIME(6) NOT NULL,
        deleted_at DATETIME(6) NULL,
        KEY idx_sessions_user (user_id, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS messages (
        message_id VARCHAR(64) PRIMARY KEY,
        session_id VARCHAR(64) NOT NULL,
        role       VARCHAR(16) NOT NULL,
        content    MEDIUMTEXT NOT NULL,
        refs_json  LONGTEXT NULL,
        created_at DATETIME(6) NOT NULL,
        -- MySQL 没有 rowid，用自增列保留“插入顺序”，
        -- 否则同一秒内的多条消息会被 message_id 字典序打乱。
        seq        BIGINT NOT NULL AUTO_INCREMENT,
        UNIQUE KEY uq_messages_seq (seq),
        KEY idx_messages_session (session_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS preferences (
        user_id    VARCHAR(64) NOT NULL,
        `key`      VARCHAR(64) NOT NULL,
        `value`    VARCHAR(512) NOT NULL,
        source     VARCHAR(32) NOT NULL DEFAULT 'explicit',
        confidence DOUBLE NOT NULL DEFAULT 1.0,
        updated_at DATETIME(6) NOT NULL,
        PRIMARY KEY (user_id, `key`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS session_memories (
        session_id                 VARCHAR(64) PRIMARY KEY,
        summary                    MEDIUMTEXT NULL,
        summary_tokens             INT NOT NULL DEFAULT 0,
        summary_covered_message_id VARCHAR(64) NULL,
        compressed                 TINYINT(1) NOT NULL DEFAULT 0,
        kept_turns                 INT NOT NULL DEFAULT 0,
        updated_at                 DATETIME(6) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS memory_settings (
        user_id           VARCHAR(64) PRIMARY KEY,
        inference_enabled TINYINT(1) NOT NULL DEFAULT 1,
        updated_at        DATETIME(6) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS users (
        user_id            VARCHAR(64) PRIMARY KEY,
        username           VARCHAR(64) NOT NULL,
        display_name       VARCHAR(128) NOT NULL DEFAULT '',
        role               VARCHAR(32) NOT NULL DEFAULT 'employee',
        department         VARCHAR(32) NOT NULL DEFAULT 'public',
        groups_json        LONGTEXT NULL,
        totp_secret_enc    VARCHAR(512) NULL,
        totp_enabled       TINYINT(1) NOT NULL DEFAULT 0,
        totp_last_step     BIGINT NOT NULL DEFAULT 0,
        failed_attempts    INT NOT NULL DEFAULT 0,
        locked_until       DATETIME(6) NULL,
        recovery_codes_json LONGTEXT NULL,
        created_at         DATETIME(6) NOT NULL,
        updated_at         DATETIME(6) NOT NULL,
        UNIQUE KEY uq_users_username (username)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS auth_events (
        event_id   VARCHAR(64) PRIMARY KEY,
        user_id    VARCHAR(64) NULL,
        username   VARCHAR(64) NOT NULL DEFAULT '',
        event_type VARCHAR(32) NOT NULL,
        success    TINYINT(1) NOT NULL DEFAULT 0,
        ip         VARCHAR(64) NOT NULL DEFAULT '',
        user_agent VARCHAR(256) NOT NULL DEFAULT '',
        detail     VARCHAR(512) NOT NULL DEFAULT '',
        created_at DATETIME(6) NOT NULL,
        KEY idx_auth_events_user (username, created_at),
        KEY idx_auth_events_type (event_type, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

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
