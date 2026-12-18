
// 认证流程状态
export type AuthStatus =
  | 'anonymous'
  | 'authenticating'
  | 'mfa_required'
  | 'verifying'
  | 'authenticated'
  | 'enroll_required'

// 登录表单
export interface LoginCredentials {
  username: string
  password: string
}

// 已认证用户的基本信息
export interface AuthUser {
  id: string
  username: string
  displayName: string
  roles: string[]
}

// 二次认证挑战
export interface MfaChallenge {
  challengeId: string
  username: string
  expiresAt: number
}

// 认证完成后的会话信息
export interface AuthSession {
  user: AuthUser
  accessToken: string
  expiresAt: number
}

export interface EnrollmentChallenge
  extends MfaChallenge {
  otpauthUrl: string
  activationToken?: string
}

export type LoginResult =
  | {
      type: 'mfa_required'
      challenge: MfaChallenge
    }
  | {
      type: 'enroll_required'
      challenge: EnrollmentChallenge
    }
  | {
      type: 'authenticated'
      session: AuthSession
    }

// 认证适配器统一接口
export interface AuthAdapter {
  login(
    credentials: LoginCredentials
  ): Promise<LoginResult>

  verifyTotp(
    challengeId: string,
    code: string
  ): Promise<AuthSession>
}