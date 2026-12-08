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
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    throw new AuthError(typeof data?.detail === 'string' ? data.detail : '创作服务暂时不可用。', response.status)
  }
  return data
}

export function submitCreation(idea) {
  return request('', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ idea }),
  })
}

export const fetchCreation = (id) => request('/' + encodeURIComponent(id))

export function publishCreation(id, metadata) {
  return request('/' + encodeURIComponent(id) + '/publish', { method: 'POST', body: metadata })
}

export async function checkPreview(task) {
  const url = new URL(task.preview_url)
  if (!['https:', 'http:'].includes(url.protocol) ||
      url.pathname !== '/game-previews/' + task.game_slug + '/index.html') {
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
