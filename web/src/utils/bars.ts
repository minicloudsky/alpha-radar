export type Bar = {
  date: string
  open: number
  high: number
  low: number
  close: number
  vol?: number | null
}

export type Period = 'D' | 'W' | 'M'
export type RangePreset = '1M' | '3M' | '6M' | '1Y' | '3Y' | 'YTD' | 'ALL' | 'custom'

function bucketKey(dateStr: string, period: Period): string {
  const d = new Date(`${dateStr}T00:00:00`)
  if (period === 'M') return dateStr.slice(0, 7)
  if (period === 'W') {
    const day = (d.getDay() + 6) % 7
    d.setDate(d.getDate() - day)
    return d.toISOString().slice(0, 10)
  }
  return dateStr
}

export function aggregate(series: Bar[], period: Period): Bar[] {
  if (period === 'D') return series
  const map = new Map<string, Bar>()
  for (const b of series) {
    const k = bucketKey(b.date, period)
    const cur = map.get(k)
    if (!cur) {
      map.set(k, { ...b, date: k, vol: Number(b.vol) || 0 })
    } else {
      cur.high = Math.max(cur.high, b.high)
      cur.low = Math.min(cur.low, b.low)
      cur.close = b.close
      cur.vol = (Number(cur.vol) || 0) + (Number(b.vol) || 0)
      cur.date = b.date
    }
  }
  return [...map.values()]
}

export function rangeBounds(
  series: Bar[],
  preset: RangePreset,
  customFrom = '',
  customTo = '',
): { from: string; to: string } {
  if (!series.length) return { from: '', to: '' }
  const last = series[series.length - 1].date
  const end = new Date(`${last}T00:00:00`)
  if (preset === 'ALL') return { from: series[0].date, to: last }
  if (preset === 'custom') {
    return {
      from: customFrom || series[0].date,
      to: customTo || last,
    }
  }
  const start = new Date(end)
  if (preset === 'YTD') {
    start.setMonth(0, 1)
  } else {
    const months: Record<string, number> = {
      '1M': 1,
      '3M': 3,
      '6M': 6,
      '1Y': 12,
      '3Y': 36,
    }
    start.setMonth(start.getMonth() - (months[preset] || 12))
  }
  return { from: start.toISOString().slice(0, 10), to: last }
}

export function filterByRange(series: Bar[], from: string, to: string): Bar[] {
  if (!from && !to) return series
  return series.filter((b) => (!from || b.date >= from) && (!to || b.date <= to))
}

function ema(values: number[], period: number): number[] {
  const k = 2 / (period + 1)
  const out: number[] = []
  let prev = values[0] ?? 0
  for (let i = 0; i < values.length; i++) {
    prev = i === 0 ? values[i] : values[i] * k + prev * (1 - k)
    out.push(prev)
  }
  return out
}

export type Indicators = {
  dif: number[]
  dea: number[]
  hist: number[]
  k: number[]
  d: number[]
  j: number[]
}

export function indicators(series: Bar[]): Indicators | null {
  if (!series.length) return null
  const closes = series.map((b) => b.close)
  const e12 = ema(closes, 12)
  const e26 = ema(closes, 26)
  const dif = closes.map((_, i) => e12[i] - e26[i])
  const dea = ema(dif, 9)
  const hist = dif.map((d, i) => (d - dea[i]) * 2)
  let k = 50
  let d = 50
  const K: number[] = []
  const D: number[] = []
  const J: number[] = []
  series.forEach((b, i) => {
    const win = series.slice(Math.max(0, i - 8), i + 1)
    const hh = Math.max(...win.map((x) => x.high))
    const ll = Math.min(...win.map((x) => x.low))
    const rsv = hh === ll ? 50 : ((b.close - ll) / (hh - ll)) * 100
    k = (k * 2) / 3 + rsv / 3
    d = (d * 2) / 3 + k / 3
    K.push(k)
    D.push(d)
    J.push(3 * k - 2 * d)
  })
  return { dif, dea, hist, k: K, d: D, j: J }
}
