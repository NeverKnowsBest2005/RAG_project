
import { apiRequest } from './client'
import type { NpcDefinition } from '../agent/types'

export function normalizePersonas(
  response: unknown
): NpcDefinition[] {
  const body = response as any

  const items = Array.isArray(body)
    ? body
    : body?.personas ?? body?.items

  if (!Array.isArray(items)) {
    throw new Error('NPC 角色目录响应格式不正确')
  }

  const result: NpcDefinition[] = []
  const ids = new Set<string>()

  for (const item of items) {
    if (
      !item ||
      typeof item.id !== 'string' ||
      !item.id.trim() ||
      typeof item.name !== 'string' ||
      !item.name.trim() ||
      ids.has(item.id)
    ) continue

    ids.add(item.id)

    const department =
      typeof item.department === 'string'
        ? item.department
        : ''

    const departmentNames: Record<string, string> = {
      hr: '人力资源部',
      it: '信息技术部',
      finance: '财务部',
      admin: '行政部'
    }

    result.push({
      id: item.id,
      name: item.name,

      title:
        departmentNames[department] ||
        department ||
        '智能助手',

      description:
        typeof item.greeting === 'string'
          ? item.greeting
          : '',

      icon:
        department === 'it'
          ? 'headset'
          : department === 'finance'
            ? 'ticket'
            : department === 'hr'
              ? 'book'
              : 'bot',

      skills: Array.isArray(item.skill_tags)
        ? item.skill_tags
            .filter(
              (tag: unknown): tag is string =>
                typeof tag === 'string'
            )
            .map((tag: string) => ({
              id: tag,
              name: tag,
              description: '角色关联技能标签'
            }))
        : [],

      enabled: item.enabled !== false
    })
  }

  return result
}

export const npcApi = {
  async listPersonas(): Promise<NpcDefinition[]> {
    const response = await apiRequest<unknown>(
      '/api/npc/personas',
      { method: 'GET' }
    )

    return normalizePersonas(response)
  }
}