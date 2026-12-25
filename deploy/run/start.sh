#!/usr/bin/env bash
# 一键启动 RAG 阶段三全栈（Linux / macOS；与 start.ps1 等价，使用 bridge + host.docker.internal）。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ENV_DIR="${ROOT}/deploy/env"
SKIP_BUILD=0
for arg in "$@"; do
  case "$arg" in
    --skip-build) SKIP_BUILD=1 ;;
    *) echo "未知参数: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "${ROOT}/data/uploads" "${ROOT}/data/audit"

ensure_env() {
  local name="$1"
  local target="${ENV_DIR}/${name}.env"
  local example="${ENV_DIR}/${name}.env.example"
  if [ ! -f "$target" ]; then
    [ -f "$example" ] || { echo "缺少环境变量模板: $example" >&2; exit 1; }
    cp "$example" "$target"
    echo "[env] 已从模板生成 $target（本地演示默认值，生产请替换密钥）"
  fi
  if [ "$name" = "backend" ]; then
    sed -i \
      -e 's/change-me-mysql-password/ragpass/g' \
      -e 's/change-me-s3-access-key/ragadmin/g' \
      -e 's/change-me-s3-secret-key/ragsecret/g' \
      -e 's/change-me-ldap-password/admin/g' \
      -e 's/change-me-llm-api-key//g' \
      -e 's/change-me-to-a-32-byte-random-string/0123456789abcdef0123456789abcdef/g' \
      -e 's/change-me-totp-encryption-key/bTYKxQ0k9TBu51J3LabbK7ik-bx1NqAY1AP-N29hcg0=/g' \
      -e 's/change-me-retrieval-token/dev-retrieval-token-0123456789abcdef/g' \
      -e 's/^DB_BACKEND=.*/DB_BACKEND=mysql/' \
      -e 's/^STORAGE_BACKEND=.*/STORAGE_BACKEND=s3/' \
      -e 's/^AUTH_MODE=.*/AUTH_MODE=ldap/' \
      -e 's/^FORCE_MOCK=.*/FORCE_MOCK=true/' \
      -e 's/^MCP_FALLBACK_LOCAL=.*/MCP_FALLBACK_LOCAL=0/' \
      -e 's#^CORS_ORIGINS=.*#CORS_ORIGINS=http://localhost:8080,http://127.0.0.1:8080,http://localhost:5173#' \
      "$target"
  elif [ "$name" = "retrieval" ]; then
    sed -i \
      -e 's/change-me-retrieval-token/dev-retrieval-token-0123456789abcdef/g' \
      -e 's/change-me-minio-access-key/ragadmin/g' \
      -e 's/change-me-minio-secret-key/ragsecret/g' \
      -e 's/^CHROMA_PORT=.*/CHROMA_PORT=18010/' \
      -e 's/^MINIO_ENDPOINT=.*/MINIO_ENDPOINT=host.docker.internal:9100/' \
      -e 's/^MINIO_ACCESS_KEY=.*/MINIO_ACCESS_KEY=ragadmin/' \
      -e 's/^MINIO_SECRET_KEY=.*/MINIO_SECRET_KEY=ragsecret/' \
      "$target"
  fi
  if grep -v '^[[:space:]]*#' "$target" | grep -q 'change-me'; then
    echo "$target 仍有 change-me 占位符，请手工替换后重试" >&2
    exit 1
  fi
}

for name in backend frontend retrieval; do ensure_env "$name"; done

run() { docker "$@"; }
ensure_image() {
  if ! docker image inspect "$1" >/dev/null 2>&1; then
    echo "[pull] $1"
    docker pull "$1"
  fi
}
wait_http() {
  local url="$1" label="$2" container="${3:-}" deadline=$((SECONDS + 120))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if curl -fsS -m 4 "$url" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  [ -n "$container" ] && docker logs --tail 50 "$container" 2>&1 || true
  echo "超时: $label 未就绪 ($url)" >&2
  return 1
}
wait_mysql() {
  local deadline=$((SECONDS + 120))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if docker exec rag-mysql mysqladmin ping -h 127.0.0.1 -uroot -prootpass --silent >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  docker logs --tail 50 rag-mysql 2>&1 || true
  echo "超时: MySQL 未就绪" >&2; return 1
}
wait_redis() {
  local deadline=$((SECONDS + 120))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if [ "$(docker exec rag-redis redis-cli ping 2>/dev/null || true)" = "PONG" ]; then return 0; fi
    sleep 1
  done
  docker logs --tail 50 rag-redis 2>&1 || true
  echo "超时: Redis 未就绪" >&2; return 1
}
wait_ldap() {
  local deadline=$((SECONDS + 120))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if docker exec rag-ldap ldapsearch -x -H ldap://localhost:389 -D "cn=admin,dc=example,dc=com" -w admin -b "dc=example,dc=com" "(uid=zhangsan)" dn >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  docker logs --tail 50 rag-ldap 2>&1 || true
  echo "超时: LDAP 未就绪" >&2; return 1
}

for name in rag-frontend rag-backend rag-retrieval rag-ldap rag-chroma rag-minio rag-redis rag-mysql; do
  docker rm -f "$name" >/dev/null 2>&1 || true
done

if [ "$SKIP_BUILD" -eq 0 ]; then
  echo "[build] 构建 rag-backend:3.0 rag-retrieval:1.0 rag-frontend:3.0"
  docker build --progress=plain -f "${ROOT}/deploy/backend.Dockerfile" -t rag-backend:3.0 "$ROOT"
  docker build --progress=plain -f "${ROOT}/deploy/retrieval.Dockerfile" -t rag-retrieval:1.0 "$ROOT"
  docker build --progress=plain -f "${ROOT}/deploy/frontend.Dockerfile" -t rag-frontend:3.0 "$ROOT"
else
  for img in rag-backend:3.0 rag-retrieval:1.0 rag-frontend:3.0; do
    docker image inspect "$img" >/dev/null 2>&1 || { echo "跳过构建但镜像不存在: $img" >&2; exit 1; }
  done
fi
for img in mysql:8.4 redis:7 bitnamilegacy/minio:latest chromadb/chroma:1.5.9 osixia/openldap:1.5.0; do ensure_image "$img"; done
for vol in rag-mysql-data rag-redis-data rag-minio-data rag-chroma-data; do docker volume create "$vol" >/dev/null; done

echo "[start] 数据容器"
docker run -d --name rag-mysql --restart unless-stopped \
  --health-cmd "mysqladmin ping -h 127.0.0.1 -uroot -prootpass --silent" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 20s \
  -p 3310:3306 \
  -v "${ROOT}/deploy/mysql/init:/docker-entrypoint-initdb.d:ro" -v rag-mysql-data:/var/lib/mysql \
  -e MYSQL_ROOT_PASSWORD=rootpass -e MYSQL_DATABASE=rag -e MYSQL_USER=rag -e MYSQL_PASSWORD=ragpass mysql:8.4 >/dev/null
docker run -d --name rag-redis --restart unless-stopped \
  --health-cmd "redis-cli ping" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 10s \
  -p 6379:6379 -v rag-redis-data:/data \
  redis:7 redis-server --appendonly yes >/dev/null
docker run -d --name rag-minio --restart unless-stopped \
  --health-cmd "curl -fsS http://127.0.0.1:9000/minio/health/live" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 20s \
  -p 9100:9000 -p 9101:9001 \
  -v rag-minio-data:/bitnami/minio/data -e MINIO_ROOT_USER=ragadmin -e MINIO_ROOT_PASSWORD=ragsecret \
  bitnamilegacy/minio:latest >/dev/null
docker run -d --name rag-chroma --restart unless-stopped \
  --health-cmd "bash -c 'exec 3<>/dev/tcp/127.0.0.1/8000; echo R0VUIC9hcGkvdjIvaGVhcnRiZWF0IEhUVFAvMS4wDQpIb3N0OiBsb2NhbGhvc3QNCkNvbm5lY3Rpb246IGNsb3NlDQoNCg== | base64 -d >&3; grep -q 200 <&3'" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 30s \
  -p 18010:8000 -v rag-chroma-data:/data \
  chromadb/chroma:1.5.9 >/dev/null
docker run -d --name rag-ldap --restart unless-stopped \
  --health-cmd "ldapsearch -x -H ldap://localhost:389 -D cn=admin,dc=example,dc=com -w admin -b dc=example,dc=com dn | grep -q dn" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 20s \
  -p 3890:389 \
  -v "${ROOT}/deploy/ldap:/container/service/slapd/assets/config/bootstrap/ldif/custom:ro" \
  -e LDAP_ORGANISATION=Example -e LDAP_DOMAIN=example.com -e LDAP_ADMIN_PASSWORD=admin -e LDAP_TLS=false \
  osixia/openldap:1.5.0 --copy-service --loglevel info >/dev/null

wait_mysql
wait_redis
wait_http "http://localhost:9100/minio/health/live" "MinIO" rag-minio
wait_http "http://localhost:18010/api/v2/heartbeat" "Chroma" rag-chroma
wait_ldap

echo "[init] 创建 MinIO buckets"
docker exec rag-minio sh -c "/opt/bitnami/minio-client/bin/mc alias set local http://127.0.0.1:9000 ragadmin ragsecret >/dev/null && /opt/bitnami/minio-client/bin/mc mb --ignore-existing local/rag-uploads >/dev/null && /opt/bitnami/minio-client/bin/mc mb --ignore-existing local/rag-exports >/dev/null"

echo "[start] 应用容器"
docker run -d --name rag-retrieval --restart unless-stopped --add-host host.docker.internal:host-gateway \
  --env-file "${ENV_DIR}/retrieval.env" -p 8100:8100 \
  -v "${ROOT}/docs/knowledge_base:/kb:ro" -v "${ROOT}/docs/skills:/skills:ro" -v "${ROOT}/data/uploads:/app/data/uploads:ro" \
  -e RETRIEVAL_ALLOWED_ROOTS=/app:/app/data/uploads:/kb:/skills rag-retrieval:1.0 >/dev/null
wait_http "http://localhost:8100/health" "rag-retrieval" rag-retrieval

docker run -d --name rag-backend --restart unless-stopped --add-host host.docker.internal:host-gateway \
  --env-file "${ENV_DIR}/backend.env" -p 8002:8000 \
  -e APP_DATA_DIR=/app/data -e CONTAINER_NAME=rag-backend \
  -v "${ROOT}/data/uploads:/app/data/uploads" -v "${ROOT}/data/audit:/app/data/audit" \
  -v "${ROOT}/docs/knowledge_base:/app/docs/knowledge_base:ro" -v "${ROOT}/docs/skills:/app/docs/skills:ro" \
  rag-backend:3.0 >/dev/null
wait_http "http://localhost:8002/health" "rag-backend" rag-backend

docker run -d --name rag-frontend --restart unless-stopped --add-host host.docker.internal:host-gateway \
  --health-cmd "wget -q -O /dev/null http://127.0.0.1/" \
  --health-interval 10s --health-timeout 5s --health-retries 10 --health-start-period 10s \
  --env-file "${ENV_DIR}/frontend.env" -p 8080:80 rag-frontend:3.0 >/dev/null
wait_http "http://localhost:8080/" "rag-frontend" rag-frontend

echo "[ok] 全栈已启动：http://localhost:8080"
