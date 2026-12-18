
import { runtimeConfig } from '../config/runtime'

import { authSessionStore } from './session'

import type { SessionStore } from './session'

// 系统权限定义
export const PERMISSIONS = {
  CHAT_USE: 'chat:use',

  SESSION_MANAGE: 'session:manage',

  KB_READ: 'kb:read',

  DOCUMENT_DOWNLOAD: 'document:download',

  DOCUMENT_UPLOAD: 'document:upload',

  DOCUMENT_REINDEX: 'document:reindex',

  DOCUMENT_DELETE: 'document:delete',

  MEMORY_MANAGE: 'memory:manage'
} as const

export type Permission =
  typeof PERMISSIONS[keyof typeof PERMISSIONS]

// 角色定义
export type Role =
  | 'admin'
  | 'kb_admin'
  | 'editor'
  | 'employee'
  | 'user'

// 普通用户的基础权限
const USER_PERMISSIONS: readonly Permission[] = [
  PERMISSIONS.CHAT_USE,
  PERMISSIONS.SESSION_MANAGE,
  PERMISSIONS.KB_READ,
  PERMISSIONS.DOCUMENT_DOWNLOAD,
  PERMISSIONS.MEMORY_MANAGE
]

// 角色与权限映射
const ROLE_PERMISSIONS:
  Readonly<Record<Role, readonly Permission[]>> = {

  admin: Object.values(PERMISSIONS),

  kb_admin: [
    ...USER_PERMISSIONS,
    PERMISSIONS.DOCUMENT_UPLOAD,
    PERMISSIONS.DOCUMENT_REINDEX,
    PERMISSIONS.DOCUMENT_DELETE
  ],

  editor: [
    ...USER_PERMISSIONS,
    PERMISSIONS.DOCUMENT_UPLOAD,
    PERMISSIONS.DOCUMENT_REINDEX
  ],

  employee: USER_PERMISSIONS,

  user: USER_PERMISSIONS
}

// 角色中文名称
const ROLE_LABELS: Record<Role, string> = {
  admin: '系统管理员',
  kb_admin: '知识库管理员',
  editor: '文档编辑者',
  employee: '员工',
  user: '普通用户'
}

// 判断是否为已定义角色
export function isKnownRole(
  role: string
): role is Role {
  return Object.prototype.hasOwnProperty.call(
    ROLE_PERMISSIONS,
    role
  )
}

// 获取角色显示名称
export function getRoleLabel(
  role: string
): string {
  return isKnownRole(role)
    ? ROLE_LABELS[role]
    : '未知角色'
}

// 权限不足异常
export class PermissionDeniedError extends Error {
  readonly code = 'PERMISSION_DENIED'
  readonly status = 403

  constructor(
    public readonly permission: Permission
  ) {
    super('当前用户没有执行此操作的权限')

    this.name = 'PermissionDeniedError'
  }
}

// 创建权限管理实例
export function createPermissionManager(
  store: SessionStore,
  authRequired: boolean
) {
  function getPermissions(): Permission[] {
    // 演示模式保留原有实验功能
    if (!authRequired) {
      return Object.values(PERMISSIONS)
    }

    // 无有效会话时拒绝所有权限
    if (!store.hasValidSession()) {
      return []
    }

    const permissions = new Set<Permission>()

    // 多角色权限取并集
    for (const role of store.roles.value) {
      if (!isKnownRole(role)) continue

      for (const permission of ROLE_PERMISSIONS[role]) {
        permissions.add(permission)
      }
    }

    return [...permissions]
  }

  // 判断是否拥有指定权限
  function hasPermission(
    permission: Permission
  ): boolean {
    return getPermissions().includes(permission)
  }

  // 判断是否拥有任意一项权限
  function hasAnyPermission(
    permissions: readonly Permission[]
  ): boolean {
    return permissions.some(
      permission => hasPermission(permission)
    )
  }

  // 判断是否拥有全部指定权限
  function hasAllPermissions(
    permissions: readonly Permission[]
  ): boolean {
    if (permissions.length === 0) return false

    return permissions.every(
      permission => hasPermission(permission)
    )
  }

  // 操作执行前的权限检查
  function requirePermission(
    permission: Permission
  ): void {
    if (!hasPermission(permission)) {
      throw new PermissionDeniedError(permission)
    }
  }

  return {
    getPermissions,
    hasPermission,
    hasAnyPermission,
    hasAllPermissions,
    requirePermission
  }
}

// 正式应用的全局权限管理实例
export const permissionManager =
  createPermissionManager(
    authSessionStore,

    runtimeConfig.ENABLE_LDAP ||
    runtimeConfig.ENABLE_TOTP
  )

export const hasPermission =
  permissionManager.hasPermission

export const requirePermission =
  permissionManager.requirePermission

export type PermissionManager =
  ReturnType<typeof createPermissionManager>