
export interface RuntimeConfig {
  API_BASE: string
  API_BASE_URL: string
  KB_API_BASE: string

  APP_NAME: string
  APP_VERSION: string
  DEPLOY_ENV: string

  AUTH_MODE: 'off' | 'ldap'
  NPC_ENABLED: boolean

  ENABLE_LDAP: boolean
  ENABLE_TOTP: boolean
  ENABLE_NPC: boolean
  ENABLE_SKILL: boolean
}

declare global {
  interface Window {
    __APP_CONFIG__?: Partial<RuntimeConfig>
  }
}

const DEFAULT_CONFIG: RuntimeConfig = {
  API_BASE: '',
  API_BASE_URL: '',
  KB_API_BASE: '',

  APP_NAME: '企业知识库智能问答系统',
  APP_VERSION: '1.0.0',
  DEPLOY_ENV: import.meta.env.DEV
    ? 'development'
    : 'production',

  AUTH_MODE: 'off',
  NPC_ENABLED: false,

  ENABLE_LDAP: false,
  ENABLE_TOTP: false,
  ENABLE_NPC: false,
  ENABLE_SKILL: false,
}

const injected = window.__APP_CONFIG__ ?? {}

const apiBase =
  injected.API_BASE_URL ||
  injected.API_BASE ||
  ''

const authMode =
  injected.AUTH_MODE ??
  (
    injected.ENABLE_LDAP || injected.ENABLE_TOTP
      ? 'ldap'
      : 'off'
  )

if (authMode !== 'off' && authMode !== 'ldap') {
  throw new Error('不支持的 AUTH_MODE 配置')
}

const npcEnabled =
  injected.NPC_ENABLED ??
  injected.ENABLE_NPC ??
  false

export const runtimeConfig: Readonly<RuntimeConfig> =
  Object.freeze({
    ...DEFAULT_CONFIG,
    ...injected,

    API_BASE: apiBase,
    API_BASE_URL: apiBase,

    KB_API_BASE:
      injected.KB_API_BASE || apiBase,

    AUTH_MODE: authMode,
    NPC_ENABLED: npcEnabled,

    ENABLE_LDAP: authMode === 'ldap',
    ENABLE_TOTP: authMode === 'ldap',
    ENABLE_NPC: npcEnabled,
  })

document.title = runtimeConfig.APP_NAME