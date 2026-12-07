let accessToken = ''

export class AuthError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

async function request(path, method = 'GET', body) {
  let response
  try {
    response = await fetch(`/api/auth/${path}`, {
      method,
      headers: {
        ...(body && { 'Content-Type': 'application/json' }),
        ...(accessToken && { Authorization: `Bearer ${accessToken}` }),
      },
      body: body && JSON.stringify(body),
    })
  } catch {
    throw new AuthError('无法连接到登录服务，请稍后重试。', 0)
  }
  if (response.status === 204) return
  const result = await response.json().catch(() => null)
  if (!response.ok || !result) {
    throw new AuthError(result?.detail || '登录服务暂时不可用，请稍后重试。', response.status)
  }
  return result
}

// Serialize cookie rotation and logout across tabs when Web Locks is available.
function withSessionLock(action) {
  return navigator.locks ? navigator.locks.request('starplay-auth', action) : action()
}

async function refresh() {
  accessToken = ''
  const result = await request('refresh', 'POST')
  accessToken = result.access_token
}

export const register = (credentials) => request('register', 'POST', credentials)

export const authProviders = () => request('providers')

export const login = (credentials) => withSessionLock(async () => {
  const result = await request('login', 'POST', credentials)
  accessToken = result.access_token
  return request('me')
})

export const currentUser = () => withSessionLock(async () => {
  if (accessToken) {
    try {
      return await request('me')
    } catch (error) {
      if (error.status !== 401) throw error
    }
  }
  await refresh()
  return request('me')
})

export const logout = () => withSessionLock(async () => {
  await request('logout', 'POST')
  accessToken = ''
})

export async function sessionFetch(path, options) {
  const send = () => fetch(path, {
    ...options,
    headers: { ...options?.headers, Authorization: `Bearer ${accessToken}` },
  })
  if (!accessToken) await currentUser()
  const response = await send()
  if (response.status !== 401) return response
  await currentUser()
  return send()
}
