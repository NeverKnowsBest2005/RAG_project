-- ============================================================
-- 种子数据（S2-02）：3 个 LDAP 用户的本地缓存行
--
-- 说明：users 表只是目录属性的缓存与审计载体，鉴权仍以 LDAP 为准。
-- user_id 必须与 auth/ldap_client.stable_user_id() 一致（sha1(username)[:8]），
-- 否则 JWT 的 sub 与数据库行对不上，/api/auth/me 会读不到 totp_enabled。
-- 由 backend/tests/v3/test_s202_db_mysql.py::test_seed_ids_match_ldap 守护。
-- ============================================================

INSERT INTO users
  (user_id, username, display_name, role, department, groups_json,
   totp_enabled, totp_last_step, failed_attempts, created_at, updated_at)
VALUES
  ('u_b07b1ba3', 'zhangsan', '张三', 'employee', 'hr', NULL, 0, 0, 0, '2026-12-14 12:20:13', '2026-12-14 12:20:13'),
  ('u_b5f0ec94', 'lisi', '李四', 'editor', 'hr', NULL, 0, 0, 0, '2026-12-14 12:20:13', '2026-12-14 12:20:13'),
  ('u_09d3bbed', 'wangwu', '王五', 'admin', 'it', NULL, 0, 0, 0, '2026-12-14 12:20:13', '2026-12-14 12:20:13')
ON DUPLICATE KEY UPDATE
  display_name = VALUES(display_name),
  role         = VALUES(role),
  department   = VALUES(department);
