const API = (
  (typeof window !== 'undefined' && (window as unknown as { AR_API_BASE?: string }).AR_API_BASE) ||
  '/api/v1'
).replace(/\/$/, '')

export async function api<T = unknown>(path: string, opts?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(opts?.headers as Record<string, string> | undefined),
  }
  const tok = (
    (typeof window !== 'undefined' && (window as unknown as { AR_API_TOKEN?: string }).AR_API_TOKEN) ||
    localStorage.getItem('AR_API_TOKEN') ||
    ''
  ).trim()
  if (tok) headers.Authorization = `Bearer ${tok}`

  const res = await fetch(`${API}${path}`, { ...opts, headers })
  const body = await res.json().catch(() => ({}))
  if (!res.ok || (typeof body.code === 'number' && body.code !== 0)) {
    throw new Error(body.message || res.statusText || 'request failed')
  }
  return body.data as T
}

export { API }
