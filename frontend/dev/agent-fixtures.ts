
import type { NpcDefinition } from '../src/agent/types'

// 仅供开发预览，不代表真实后端角色配置
export const previewNpcs: NpcDefinition[] = [
  {
    id: 'general',
    name: '通用知识助手',
    title: '企业知识问答',
    description:
      '基于企业内部知识库提供通用问答与文档检索服务。',
    icon: 'bot',
    enabled: true,
    skills: [
      {
        id: 'kb_search',
        name: '知识检索',
        description: '检索企业知识库中的相关文档'
      },
      {
        id: 'citation',
        name: '引用生成',
        description: '展示回答对应的知识来源'
      }
    ]
  },

  {
    id: 'it_support',
    name: 'IT 运维助手',
    title: '技术支持与故障排查',
    description:
      '协助分析常见 IT 故障，提供运维知识和工单处理建议。',
    icon: 'headset',
    enabled: true,
    skills: [
      {
        id: 'kb_search',
        name: '知识检索',
        description: '查询企业运维知识库'
      },
      {
        id: 'diagnosis',
        name: '故障诊断',
        description: '分析故障现象并提供排查建议'
      },
      {
        id: 'ticket_create',
        name: '工单创建',
        description: '提交需要进一步处理的问题'
      }
    ]
  },

  {
    id: 'policy',
    name: '制度顾问',
    title: '企业制度与流程咨询',
    description:
      '帮助员工查询企业制度、管理规范与业务办理流程。',
    icon: 'book',
    enabled: true,
    skills: [
      {
        id: 'policy_search',
        name: '制度检索',
        description: '查找相关企业管理制度'
      },
      {
        id: 'process_explain',
        name: '流程解读',
        description: '解释业务办理步骤'
      }
    ]
  },

  {
    id: 'ticket_assistant',
    name: '工单助手',
    title: '业务工单处理',
    description:
      '面向工单创建、状态查询和后续处理流程。',
    icon: 'ticket',
    enabled: true,
    skills: [
      {
        id: 'ticket_create',
        name: '工单创建',
        description: '创建业务处理工单'
      },
      {
        id: 'ticket_query',
        name: '工单查询',
        description: '查询已有工单的处理状态'
      }
    ]
  }
]