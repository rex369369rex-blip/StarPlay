import { sessionFetch } from './auth'

export async function gameRequest(path, { authenticated = false, method = 'GET', body } = {}) {
  const send = authenticated ? sessionFetch : fetch
  let response
  try {
    response = await send('/api/' + path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch (error) {
    if (error.status) throw error
    throw new Error('暂时无法连接作品服务，请稍后重试。')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok || !data) {
    const detail = typeof data?.detail === 'string' ? data.detail : '作品服务暂时不可用，请稍后重试。'
    throw Object.assign(new Error(detail), { status: response.status })
  }
  return data
}

export function listGames(params, authenticated) {
  return gameRequest('games?' + new URLSearchParams(params), { authenticated })
}

export function listHotGames(params, authenticated) {
  return gameRequest('feed/hot?' + new URLSearchParams(params), { authenticated })
}

export function listFavorites(limit, offset) {
  return gameRequest('me/favorites?' + new URLSearchParams({ limit, offset }), { authenticated: true })
}

export function setFavorite(slug, favorited) {
  return gameRequest(`games/${slug}/favorite`, { authenticated: true, method: 'PUT', body: { favorited } })
}

export function recordPlay(slug, id) {
  return gameRequest(`games/${slug}/plays`, { method: 'POST', body: { id } })
}

export async function submitInteraction(path, method, body) {
  let { status } = await gameRequest(path, { authenticated: true, method, body })
  for (let attempt = 0; status === 'pending' && attempt < 20; attempt += 1) {
    await new Promise(resolve => setTimeout(resolve, 500))
    ;({ status } = await gameRequest(`game-interactions/${body.id}`, { authenticated: true }))
  }
  if (status === 'pending') throw new Error('队列仍在处理，请稍后重试确认。')
  if (status === 'failed') throw Object.assign(new Error('作品或账号已不可用，未能保存操作。'), { terminal: true })
}
