import { useEffect, useRef } from 'react'
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from 'lightweight-charts'
import type { Bar } from '../utils/bars'

type Props = {
  bars: Bar[]
  height?: number
}

function toTs(date: string): UTCTimestamp {
  return Math.floor(new Date(`${date}T00:00:00+08:00`).getTime() / 1000) as UTCTimestamp
}

export function KLineChart({ bars, height = 480 }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volRef = useRef<ISeriesApi<'Histogram'> | null>(null)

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
        vertLines: { color: 'rgba(36, 50, 71, 0.55)' },
        horzLines: { color: 'rgba(36, 50, 71, 0.55)' },
      },
      rightPriceScale: { borderColor: '#243247' },
      timeScale: {
        borderColor: '#243247',
        timeVisible: false,
      },
      crosshair: {
        vertLine: { color: 'rgba(20, 184, 166, 0.45)' },
        horzLine: { color: 'rgba(20, 184, 166, 0.45)' },
      },
    })

    const candle = chart.addSeries(CandlestickSeries, {
      upColor: '#f87171',
      downColor: '#34d399',
      borderUpColor: '#f87171',
      borderDownColor: '#34d399',
      wickUpColor: '#f87171',
      wickDownColor: '#34d399',
    })

    const vol = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceScaleId: 'vol',
    })
    chart.priceScale('vol').applyOptions({
      scaleMargins: { top: 0.78, bottom: 0 },
    })
    chart.priceScale('right').applyOptions({
      scaleMargins: { top: 0.08, bottom: 0.28 },
    })

    chartRef.current = chart
    candleRef.current = candle
    volRef.current = vol

    const ro = new ResizeObserver(() => {
      if (wrapRef.current) {
        chart.applyOptions({ width: wrapRef.current.clientWidth })
      }
    })
    ro.observe(el)

    return () => {
      ro.disconnect()
      chart.remove()
      chartRef.current = null
      candleRef.current = null
      volRef.current = null
    }
  }, [height])

  useEffect(() => {
    if (!candleRef.current || !volRef.current) return
    const candleData = bars.map((b) => ({
      time: toTs(b.date),
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
    }))
    const volData = bars.map((b) => ({
      time: toTs(b.date),
      value: Number(b.vol) || 0,
      color: b.close >= b.open ? 'rgba(248, 113, 113, 0.45)' : 'rgba(52, 211, 153, 0.45)',
    }))
    candleRef.current.setData(candleData)
    volRef.current.setData(volData)
    chartRef.current?.timeScale().fitContent()
  }, [bars])

  return <div className="ar-chart-wrap" ref={wrapRef} style={{ height }} />
}
