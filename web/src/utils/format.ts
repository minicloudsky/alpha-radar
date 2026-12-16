export function fmtDate(v: unknown): string {
  return v ? String(v).slice(0, 10) : '—'
}

export function num(v: unknown, d = 2): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return Number(v).toLocaleString('zh-CN', {
    maximumFractionDigits: d,
    minimumFractionDigits: 0,
  })
}

export function pct(v: unknown): string {
  return v == null || Number.isNaN(Number(v)) ? '—' : `${Number(v).toFixed(1)}%`
}

export function money(v: unknown): string {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  const abs = Math.abs(n)
  if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿`
  if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万`
  return n.toFixed(2)
}

export function parseJSON<T>(v: unknown, fallback: T): T {
  if (v == null) return fallback
  if (typeof v === 'object') return v as T
  try {
    return JSON.parse(String(v)) as T
  } catch {
    return fallback
  }
}
