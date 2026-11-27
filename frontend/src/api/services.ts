// src/api/services.ts
// 依据组长第二阶段计划书 §6.2 的接口路径起草。
// 正式字段、列表响应包裹结构、上传 FormData 字段等需以 v2 契约为准。
import {
  apiRequest,
  apiUrl,
  jsonBody,
  ApiError,
  DEMO_USER_ID
} from './client'

export type JobStage =
  | 'queued' | 'parsing' | 'chunking' | 'embedding'
  | 'indexing' | 'ready' | 'failed' | 'deleted'

export interface IngestJob {
  job_id: string
  doc_id: string
  status: string
  stage: JobStage
  progress: number
  attempts?: number
  error?: { code?: string; message?: string } | string | null
}

export interface DocumentRecord {
  doc_id: string
  kb_id?: string
  doc_name: string
  mime?: string
  size_bytes: number
  status: JobStage | 'processing'
  chunk_count?: number
  job?: Pick<
    IngestJob,
    'job_id' | 'stage' | 'progress' | 'error'
  > | null
  error?: { code?: string; message?: string } | string | null
}

export interface UploadResult {
  document: DocumentRecord
  deduped: boolean
}

export interface DocumentListResponse {
  items: DocumentRecord[]
  total: number
  limit: number
  offset: number
}

export interface DocumentContext {
  doc_id?: string
  doc_name?: string
  page_no?: number
  start_line?: number
  end_line?: number
  text?: string
  lines?: Array<{ no: number; text: string }>
}

const id = (value: string | number) => encodeURIComponent(String(value))

export const documentApi = {
  
upload(
  file: File,
  kbId?: string,
  onProgress?: (percent: number) => void
): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const form = new FormData()

    form.append('file', file)

    const url = apiUrl(
      '/api/documents',
      kbId ? { kb_id: kbId } : {}
    )

    xhr.open('POST', url)
    xhr.setRequestHeader('X-User-Id', DEMO_USER_ID)
    xhr.responseType = 'json'

    // 监听真实文件传输进度
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) {
        const percent = Math.round(
          event.loaded / event.total * 100
        )
        onProgress?.(percent)
      }
    }

    xhr.onload = () => {
      const body = xhr.response

      if (xhr.status >= 200 && xhr.status < 300) {
        if (!body?.doc_id) {
          reject(new ApiError(
            xhr.status,
            'INVALID_RESPONSE',
            '后端未返回有效文档 ID'
          ))
          return
        }

        resolve({
          document: body,
          deduped: xhr.status === 200 ||
                   body.dedupe === true
        })
      } else {
        reject(new ApiError(
          xhr.status,
          body?.error?.code ||
            body?.code ||
            `HTTP_${xhr.status}`,
          body?.error?.message ||
            body?.message ||
            '文件上传失败'
        ))
      }
    }

    xhr.onerror = () => {
      reject(new ApiError(
        0,
        'NETWORK_ERROR',
        '无法连接后端，请检查服务和跨域设置'
      ))
    }

    xhr.onabort = () => {
      reject(new ApiError(
        0,
        'UPLOAD_ABORTED',
        '上传已取消'
      ))
    }

    xhr.send(form)
  })
},
  
  list(params: { kb_id?: string; status?: string; q?: string; limit?: number; offset?: number } = {}) {
    return apiRequest<DocumentListResponse>(
      '/api/documents', {}, params
    )
  },
  detail(docId: string) {
    return apiRequest<DocumentRecord>(`/api/documents/${id(docId)}`)
  },
  remove(docId: string) {
    return apiRequest<unknown>(`/api/documents/${id(docId)}`, { method: 'DELETE' })
  },
  reindex(docId: string) {
    return apiRequest<unknown>(`/api/documents/${id(docId)}/reindex`, { method: 'POST' })
  },
  content(docId: string, locator: { around_line?: number; page?: number }) {
    return apiRequest<DocumentContext>(`/api/documents/${id(docId)}/content`, {}, locator)
  },
  fileUrl(docId: string) {
    // 仅在允许普通 URL 访问的同源/已配置认证场景下使用。
    return apiUrl(`/api/documents/${id(docId)}/file`)
  },
}

export const jobApi = {
  detail(jobId: string) {
    return apiRequest<IngestJob>(`/api/jobs/${id(jobId)}`)
  },
}


export const sessionApi = {
  list(_userId?: string) {
    return apiRequest<unknown>('/api/sessions')
  },

  create(data: { title?: string } = {}) {
    return apiRequest<unknown>('/api/sessions', {
      method: 'POST',
      body: jsonBody(data)
    })
  },

  rename(sessionId: string, title: string) {
    return apiRequest<unknown>(
      `/api/sessions/${id(sessionId)}`,
      {
        method: 'PATCH',
        body: jsonBody({ title })
      }
    )
  },

  remove(sessionId: string) {
    return apiRequest<unknown>(
      `/api/sessions/${id(sessionId)}`,
      { method: 'DELETE' }
    )
  },

  messages(
    sessionId: string,
    params: { limit?: number; offset?: number } = {}
  ) {
    return apiRequest<unknown>(
      `/api/sessions/${id(sessionId)}/messages`,
      {},
      params
    )
  }
}

export const preferenceApi = {
  list(userId: string) {
    return apiRequest<unknown>(`/api/users/${id(userId)}/preferences`)
  },
  // PUT 的具体 JSON 请求体形状待正式契约确认。
  put(userId: string, key: string, value: string) {
    return apiRequest<unknown>(`/api/users/${id(userId)}/preferences/${id(key)}`, {
      method: 'PUT', body: jsonBody({ value }),
    })
  },
  remove(userId: string, key: string) {
    return apiRequest<unknown>(`/api/users/${id(userId)}/preferences/${id(key)}`, {
      method: 'DELETE',
    })
  },
  memorySettings(userId: string) {
    return apiRequest<{ inference_enabled: boolean }>(
      `/api/users/${id(userId)}/memory-settings`
    )
  },
  updateMemorySettings(userId: string, inferenceEnabled: boolean) {
    return apiRequest<{ inference_enabled: boolean }>(
      `/api/users/${id(userId)}/memory-settings`,
      {
        method: 'PUT',
        body: jsonBody({ inference_enabled: inferenceEnabled }),
      }
    )
  },
}

export const systemApi = {
  health() {
    return apiRequest<unknown>('/health')
  },
  knowledgeStats() {
    return apiRequest<unknown>('/api/kb/stats')
  },
}
