---
name: npc-handoff
title: 转人工
description: 知识库无法解决时，询问必要信息并创建工单
domain: service
tags: [转人工, 客服, 工单]
keywords: [转人工, 人工, 客服, 工单]
allowed_tools: [kb_search, kb_get_document, ticket_create, ticket_query]
---

# 转人工

## 适用场景

知识库没有答案、用户明确要求人工，或问题需要 IT/HR 现场处理。

## 输入

- 用户问题。
- 可选：联系人、地点、问题描述。

## 处理顺序

1. 先用 `kb_search` 做最后一次检索。
2. 如果仍没有答案，向用户确认联系人、地点和问题描述。
3. 使用 `ticket_create` 创建工单。
4. 回答必须包含工单号、状态和下一步。

## 输出格式

- 已确认的信息。
- 工单号、状态、下一步。

## 禁止事项

- 不要伪造工单号。
- 不要把没有验证的猜测当成人工处理结果。
