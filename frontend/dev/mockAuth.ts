
import type {
  AuthAdapter,
  AuthSession,
  MfaChallenge
} from '../src/auth/types'

function delay(ms: number) {
  return new Promise<void>(resolve =>
    setTimeout(resolve, ms)
  )
}

// 每个测试实例拥有独立的认证挑战
export function createMockAuth(
  requireMfa = true
): AuthAdapter {
  if (!import.meta.env.DEV) {
    throw new Error(
      '模拟认证仅允许在开发环境运行'
    )
  }

  let pendingChallenge:
    MfaChallenge | null = null

  function createSession(
    username: string
  ): AuthSession {
    return {
      user: {
        id: 'mock-user',
        username,
        displayName: '模拟测试用户',
        roles: ['user']
      },

      // 不是 JWT，也不能用于真实 API
      accessToken: 'MOCK_TEST_ONLY',

      expiresAt: Date.now() + 60 * 60 * 1000
    }
  }

  return {
    async login(credentials) {
      pendingChallenge = null

      await delay(800)

      if (
        credentials.username !== 'test_user' ||
        credentials.password !== 'test123456'
      ) {
        throw new Error('账号或密码错误')
      }

      if (!requireMfa) {
        return {
          type: 'authenticated',
          session: createSession(
            credentials.username
          )
        }
      }

      pendingChallenge = {
        challengeId: crypto.randomUUID(),
        username: credentials.username,

        // 模拟认证挑战有效期：60 秒
        expiresAt: Date.now() + 60 * 1000
      }

      return {
        type: 'mfa_required',
        challenge: pendingChallenge
      }
    },

    async verifyTotp(challengeId, code) {
      await delay(800)

      if (
        !pendingChallenge ||
        pendingChallenge.challengeId !==
          challengeId
      ) {
        throw new Error('无效的认证挑战')
      }

      if (
        Date.now() >=
        pendingChallenge.expiresAt
      ) {
        pendingChallenge = null

        throw new Error(
          '认证挑战已过期，请返回重新登录'
        )
      }

      if (code !== '123456') {
        throw new Error(
          '验证码错误，请重新输入'
        )
      }

      const username =
        pendingChallenge.username

      // 模拟挑战只能成功使用一次
      pendingChallenge = null

      return createSession(username)
    }
  }
}