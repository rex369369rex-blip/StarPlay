import { AuthError, sessionFetch } from './auth'

export const defaultCover = '/discover-landscape.webp'

async function request(path = '', options) {
  let response
  try {
    response = await sessionFetch('/api/create/tasks' + path, options)
  } catch (error) {
    if (error instanceof AuthError) throw error
    throw new Error('暂时无法连接创作服务。')
  }
  if (response.status === 204) return null
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    throw new AuthError(typeof data?.detail === 'string' ? data.detail : '创作服务暂时不可用。', response.status)
  }
  return data
}

export function submitCreation(idea, conversationId, attachments = [], sourceTaskId, reuseAttachmentsFrom) {
  const data = { idea, conversation_id: conversationId, source_task_id: sourceTaskId,
    reuse_attachments_from: reuseAttachmentsFrom }
  if (attachments.length) {
    const body = new FormData()
    for (const [name, value] of Object.entries(data)) {
      if (value) body.append(name, value)
    }
    for (const attachment of attachments) body.append('files', attachment.file, attachment.name)
    return request('', { method: 'POST', body })
  }
  return request('', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export function fetchMyWorks(limit, offset) {
  return request('/me/works?' + new URLSearchParams({ limit, offset }))
}

export function fetchConversations(limit, offset) {
  return request('/me/conversations?' + new URLSearchParams({ limit, offset }))
}

export function deleteConversation(conversationId) {
  return request('/me/conversations/' + encodeURIComponent(conversationId), { method: 'DELETE' })
}

export function fetchConversation(taskId, signal) {
  return request('/' + encodeURIComponent(taskId) + '/conversation', { signal })
}

export async function streamCreation(id, lastId, signal, onEvent) {
  const response = await sessionFetch('/api/create/tasks/' + encodeURIComponent(id) + '/events', {
    signal,
    headers: { Accept: 'text/event-stream', ...(lastId && { 'Last-Event-ID': lastId }) },
  })
  if (!response.ok || !response.body || !response.headers.get('Content-Type')?.startsWith('text/event-stream')) {
    const details = await response.json().catch(() => null)
    throw new AuthError(details?.detail || '无法连接生成进度。', response.status)
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) return
      buffer += value
      let boundary
      while ((boundary = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        const fields = Object.fromEntries(block.split('\n').filter((line) => /^[a-z]+:/.test(line)).map((line) => {
          const at = line.indexOf(':')
          return [line.slice(0, at), line.slice(at + 1).trimStart()]
        }))
        if (fields.event && fields.data) await onEvent(fields.event, JSON.parse(fields.data), fields.id)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export function publishCreation(id, metadata) {
  return request('/' + encodeURIComponent(id) + '/publish', { method: 'POST', body: metadata })
}

export async function checkPreview(task) {
  const url = new URL(task.preview_url)
  const prefix = '/game-previews/' + task.game_slug + '/'
  const entry = url.pathname.slice(prefix.length)
  if (!['https:', 'http:'].includes(url.protocol) || url.origin === window.location.origin || !url.pathname.startsWith(prefix) ||
      (entry !== 'index.html' && entry !== 'v' + task.version + '/' + task.task_id + '/index.html')) {
    throw new Error('预览地址无效。')
  }
  const response = await fetch(url, {
    headers: { Range: 'bytes=0-0' }, credentials: 'omit', referrerPolicy: 'no-referrer',
    redirect: 'error', signal: AbortSignal.timeout(10000),
  })
  if (response.body) await response.body.cancel().catch(() => {})
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('text/html')) {
    throw new Error('暂时无法打开预览。')
  }
  return url.href
}
