import { useEffect, useRef } from 'react'
import {
  ColorType,
  createChart,
  LineSeries,
  type IChartApi,
  type UTCTimestamp,
} from 'lightweight-charts'

type Point = { date: string; value: number; value2?: number | null }

type Props = {
  series: Point[]
  height?: number
  dual?: boolean
}

function toTs(date: string): UTCTimestamp {
  return Math.floor(new Date(`${String(date).slice(0, 10)}T00:00:00+08:00`).getTime() / 1000) as UTCTimestamp
}

export function LineChart({ series, height = 200, dual = false }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const chart = createChart(el, {
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#0a101c' },
        textColor: '#94a3b8',
        fontFamily: '"IBM Plex Sans", sans-serif',
      },
      grid: {
        vertLines: { color: 'rgba(36, 50, 71, 0.45)' },
        horzLines: { color: 'rgba(36, 50, 71, 0.45)' },
      },
      rightPriceScale: { borderColor: '#243247' },
      timeScale: { borderColor: '#243247', timeVisible: false },
    })
    const main = chart.addSeries(LineSeries, {
      color: '#14b8a6',
      lineWidth: 2,
    })
    const bench = dual
      ? chart.addSeries(LineSeries, { color: '#64748b', lineWidth: 1 })
      : null

    chartRef.current = chart
    const ro = new ResizeObserver(() => {
      if (wrapRef.current) chart.applyOptions({ width: wrapRef.current.clientWidth })
    })
    ro.observe(el)

    const apply = () => {
      main.setData(series.map((p) => ({ time: toTs(p.date), value: p.value })))
      if (bench) {
        bench.setData(
          series
            .filter((p) => p.value2 != null && Number.isFinite(Number(p.value2)))
            .map((p) => ({ time: toTs(p.date), value: Number(p.value2) })),
        )
      }
      chart.timeScale().fitContent()
    }
    apply()

    return () => {
      ro.disconnect()
      chart.remove()
      chartRef.current = null
    }
  }, [series, height, dual])

  return <div className="ar-chart-wrap" ref={wrapRef} style={{ height }} />
}
