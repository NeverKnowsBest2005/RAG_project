
#!/bin/sh
set -eu

CONFIG_DIR="/tmp/runtime-config"
CONFIG_FILE="${CONFIG_DIR}/config.js"

mkdir -p "$CONFIG_DIR"

validate_bool() {
    case "$2" in
        true|false) ;;
        *)
            echo "[runtime-config] $1 必须为 true 或 false" >&2
            exit 1
            ;;
    esac
}

ENABLE_LDAP="${ENABLE_LDAP:-false}"
ENABLE_TOTP="${ENABLE_TOTP:-false}"
ENABLE_NPC="${ENABLE_NPC:-false}"
ENABLE_SKILL="${ENABLE_SKILL:-false}"

validate_bool ENABLE_LDAP "$ENABLE_LDAP"
validate_bool ENABLE_TOTP "$ENABLE_TOTP"
validate_bool ENABLE_NPC "$ENABLE_NPC"
validate_bool ENABLE_SKILL "$ENABLE_SKILL"

# 兼容旧认证开关
if [ "$ENABLE_LDAP" = "true" ] || [ "$ENABLE_TOTP" = "true" ]; then
    LEGACY_AUTH_MODE="ldap"
else
    LEGACY_AUTH_MODE="off"
fi

AUTH_MODE="${AUTH_MODE:-$LEGACY_AUTH_MODE}"

case "$AUTH_MODE" in
    off)
        ENABLE_LDAP=false
        ENABLE_TOTP=false
        ;;
    ldap)
        ENABLE_LDAP=true
        ENABLE_TOTP=true
        ;;
    *)
        echo "[runtime-config] AUTH_MODE 不合法" >&2
        exit 1
        ;;
esac

NPC_ENABLED="${NPC_ENABLED:-$ENABLE_NPC}"
validate_bool NPC_ENABLED "$NPC_ENABLED"

API_BASE_URL="${API_BASE_URL:-${API_BASE:-/}}"
KB_API_BASE="${KB_API_BASE:-$API_BASE_URL}"

CONFIG_JSON=$(jq -n \
    --arg api "$API_BASE_URL" \
    --arg kb "$KB_API_BASE" \
    --arg name "${APP_NAME:-企业知识库智能问答系统}" \
    --arg version "${APP_VERSION:-1.4.0}" \
    --arg env "${DEPLOY_ENV:-docker}" \
    --arg auth "$AUTH_MODE" \
    --argjson ldap "$ENABLE_LDAP" \
    --argjson totp "$ENABLE_TOTP" \
    --argjson npc "$NPC_ENABLED" \
    --argjson skill "$ENABLE_SKILL" \
    '{
        API_BASE: $api,
        API_BASE_URL: $api,
        KB_API_BASE: $kb,
        APP_NAME: $name,
        APP_VERSION: $version,
        DEPLOY_ENV: $env,
        AUTH_MODE: $auth,
        NPC_ENABLED: $npc,
        ENABLE_LDAP: $ldap,
        ENABLE_TOTP: $totp,
        ENABLE_NPC: $npc,
        ENABLE_SKILL: $skill
    }')

printf 'window.__APP_CONFIG__ = %s;\n' \
    "$CONFIG_JSON" > "${CONFIG_FILE}.tmp"

mv "${CONFIG_FILE}.tmp" "$CONFIG_FILE"

echo "[runtime-config] 配置文件生成成功"