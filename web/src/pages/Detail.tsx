import {
  AutoComplete,
  Card,
  Col,
  DatePicker,
  Descriptions,
  Radio,
  Row,
  Segmented,
  Space,
  Table,
  Typography,
  message,
} from 'antd'
import type { Dayjs } from 'dayjs'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { KLineChart } from '../components/KLineChart'
import { ScoreProcess } from '../components/ScoreProcess'
import {
  aggregate,
  filterByRange,
  indicators,
  rangeBounds,
  type Bar,
  type Period,
  type RangePreset,
} from '../utils/bars'
import { fmtDate, money, num, pct } from '../utils/format'

const { Title, Text, Paragraph } = Typography

type Kind = 'stock' | 'etf' | 'fund'

const RANGE_OPTS: { label: string; value: RangePreset }[] = [
  { label: '1M', value: '1M' },
  { label: '3M', value: '3M' },
  { label: '6M', value: '6M' },
  { label: '1Y', value: '1Y' },
  { label: '3Y', value: '3Y' },
  { label: 'YTD', value: 'YTD' },
  { label: 'ALL', value: 'ALL' },
  { label: '自定义', value: 'custom' },
]

export function DetailPage() {
  const { symbol: routeSymbol } = useParams()
  const [sp] = useSearchParams()
  const nav = useNavigate()
  const kindParam = (sp.get('kind') as Kind) || 'stock'

  const [kind, setKind] = useState<Kind>(kindParam)
  const [symbol, setSymbol] = useState(routeSymbol || '')
  const [picker, setPicker] = useState(routeSymbol || '')
  const [options, setOptions] = useState<{ value: string; label: string }[]>([])
  const [series, setSeries] = useState<Bar[]>([])
  const [title, setTitle] = useState('选择标的')
  const [meta, setMeta] = useState('')
  const [fundamentals, setFundamentals] = useState<[string, string][]>([])
  const [finRows, setFinRows] = useState<Record<string, unknown>[]>([])
  const [period, setPeriod] = useState<Period>('D')
  const [preset, setPreset] = useState<RangePreset>('1Y')
  const [customRange, setCustomRange] = useState<[Dayjs | null, Dayjs | null]>([null, null])
  const [loading, setLoading] = useState(false)
  const [rec, setRec] = useState<Record<string, unknown> | null>(null)

  useEffect(() => {
    if (routeSymbol) {
      setSymbol(routeSymbol)
      setPicker(routeSymbol)
      setKind(kindParam)
    }
  }, [routeSymbol, kindParam])

  useEffect(() => {
    if (!symbol) return
    let cancelled = false
    ;(async () => {
      setLoading(true)
      setRec(null)
      try {
        try {
          const data = await api<{ items?: Record<string, unknown>[] }>(
            `/recommendations/latest?asset_class=${kind}&limit=40`,
          )
          const hit = (data.items || []).find((r) => r.symbol === symbol) || null
          if (!cancelled) setRec(hit)
        } catch {
          if (!cancelled) setRec(null)
        }
        if (kind === 'stock') {
          const p = await api<{
            instrument: Record<string, unknown>
            financial?: Record<string, unknown>
            financials?: Record<string, unknown>[]
            valuation?: Record<string, unknown>
            bars?: Record<string, unknown>[]
          }>(`/instruments/${encodeURIComponent(symbol)}/profile`)
          if (cancelled) return
          const bars = (p.bars || [])
            .slice()
            .reverse()
            .map((b) => ({
              date: fmtDate(b.trade_date),
              open: +Number(b.open),
              high: +Number(b.high),
              low: +Number(b.low),
              close: +Number(b.close),
              vol: b.amount as number,
            }))
          setSeries(bars)
          setTitle(`${String(p.instrument.name)} ${symbol}`)
          const l1 = String(p.instrument.industry_l1 || '')
          const l2 = String(p.instrument.industry || '行业未标注')
          setMeta(`${String(p.instrument.exchange || '')} · ${l1 ? `${l1} / ${l2}` : l2}`)
          const fin = p.financial
          const val = p.valuation
          const gm = fin?.gross_margin as number | undefined
          const grossProfit =
            fin?.revenue != null && gm != null ? (Number(fin.revenue) * Number(gm)) / 100 : null
          setFundamentals([
            ['成立日期', fmtDate(p.instrument.found_date)],
            ['上市日期', fmtDate(p.instrument.list_date)],
            ['申万一级', String(p.instrument.industry_l1 || '—')],
            ['行业', String(p.instrument.industry || '—')],
            ['报告期', fmtDate(fin?.end_date)],
            ['营业收入', money(fin?.revenue)],
            ['净利润', money(fin?.n_income)],
            ['毛利润', grossProfit != null ? money(grossProfit) : '—'],
            ['毛利率', gm != null ? pct(gm) : '—'],
            ['ROE', fin?.roe != null ? pct(fin.roe) : '—'],
            ['营收同比', fin?.revenue_yoy != null ? pct(fin.revenue_yoy) : '—'],
            ['净利同比', fin?.n_income_yoy != null ? pct(fin.n_income_yoy) : '—'],
            ['资产负债率', fin?.debt_to_asset != null ? pct(fin.debt_to_asset) : '—'],
            ['PE TTM', num(val?.pe_ttm, 2)],
            ['PB', num(val?.pb, 2)],
            ['总市值', val?.total_mv != null ? money(val.total_mv) : '—'],
          ])
          setFinRows((p.financials || []).slice(0, 6))
        } else if (kind === 'etf') {
          const [data, profile] = await Promise.all([
            api<{ items?: Record<string, unknown>[] }>(`/funds/${encodeURIComponent(symbol)}/bars?limit=1500`),
            api<Record<string, unknown>>(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
          ])
          if (cancelled) return
          const bars = (data.items || [])
            .slice()
            .reverse()
            .map((b) => ({
              date: fmtDate(b.trade_date),
              open: +Number(b.open),
              high: +Number(b.high),
              low: +Number(b.low),
              close: +Number(b.close),
              vol: b.amount as number,
            }))
          setSeries(bars)
          setTitle(`${String(profile?.name || 'ETF')} ${symbol}`)
          setMeta(`ETF · ${String(profile?.fund_type || '场内基金')}`)
          setFundamentals([
            ['成立日期', fmtDate(profile?.found_date)],
            ['类型', String(profile?.fund_type || '—')],
            ['管理人', String(profile?.management || '—')],
            ['最新净值', num(bars.at(-1)?.close, 3)],
          ])
          setFinRows([])
        } else {
          const [data, profile] = await Promise.all([
            api<{ items?: Record<string, unknown>[] }>(`/funds/${encodeURIComponent(symbol)}/nav?limit=1500`),
            api<Record<string, unknown>>(`/funds/${encodeURIComponent(symbol)}/profile`).catch(() => null),
          ])
          if (cancelled) return
          const items = (data.items || []).slice().reverse()
          const bars = items.map((b) => ({
            date: fmtDate(b.nav_date),
            open: +Number(b.unit_nav),
            high: +Number(b.unit_nav),
            low: +Number(b.unit_nav),
            close: +Number(b.unit_nav),
            vol: b.daily_return as number,
          }))
          setSeries(bars)
          setTitle(`${String(profile?.name || '基金')} ${symbol}`)
          setMeta(`场外基金 · ${String(profile?.fund_type || '单位净值')}`)
          setFundamentals([
            ['成立日期', fmtDate(profile?.found_date)],
            ['类型', String(profile?.fund_type || '—')],
            ['管理人', String(profile?.management || '—')],
            ['基金经理', String(profile?.fund_manager || '—')],
            ['最新净值', num(bars.at(-1)?.close, 4)],
          ])
          setFinRows([])
        }
      } catch (e) {
        if (!cancelled) message.error(e instanceof Error ? e.message : String(e))
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [symbol, kind])

  const viewBars = useMemo(() => {
    const { from, to } = rangeBounds(
      series,
      preset,
      customRange[0]?.format('YYYY-MM-DD') || '',
      customRange[1]?.format('YYYY-MM-DD') || '',
    )
    return aggregate(filterByRange(series, from, to), period)
  }, [series, period, preset, customRange])

  const ind = useMemo(() => indicators(viewBars), [viewBars])
  const lastInd = ind && ind.dif.length ? ind.dif.length - 1 : -1

  async function searchPicker(text: string) {
    setPicker(text)
    const q = text.trim()
    if (!q) {
      setOptions([])
      return
    }
    try {
      if (kind === 'stock') {
        const data = await api<{ items?: { symbol: string; name: string }[] }>(
          `/instruments?q=${encodeURIComponent(q)}&page_size=12`,
        )
        setOptions((data.items || []).map((it) => ({ value: it.symbol, label: `${it.name}  ${it.symbol}` })))
      } else {
        const market = kind === 'etf' ? 'E' : 'O'
        const data = await api<{ items?: { symbol: string; name: string }[] }>(
          `/funds?q=${encodeURIComponent(q)}&market=${market}&page_size=12`,
        )
        setOptions((data.items || []).map((it) => ({ value: it.symbol, label: `${it.name}  ${it.symbol}` })))
      }
    } catch {
      setOptions([])
    }
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head">
        <Title level={2} style={{ margin: 0 }}>
          行情与基本面
        </Title>
        <Paragraph type="secondary" style={{ marginBottom: 0 }}>
          标准 K 线 · 日/周/月 · 区间预设。
        </Paragraph>
      </div>

      <Space wrap>
        <Segmented
          value={kind}
          options={[
            { label: '股票', value: 'stock' },
            { label: 'ETF', value: 'etf' },
            { label: '基金', value: 'fund' },
          ]}
          onChange={(v) => {
            setKind(v as Kind)
            setSeries([])
          }}
        />
        <AutoComplete
          style={{ width: 280 }}
          options={options}
          value={picker}
          onSearch={(t) => void searchPicker(t)}
          onSelect={(v) => {
            setSymbol(v)
            setPicker(v)
            nav(`/detail/${encodeURIComponent(v)}?kind=${kind}`)
          }}
          placeholder="搜索名称 / 代码"
        />
      </Space>

      <Card loading={loading} title={title} extra={<Text type="secondary">{meta}</Text>}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Radio.Group
            optionType="button"
            buttonStyle="solid"
            value={period}
            onChange={(e) => setPeriod(e.target.value)}
            options={[
              { label: '日', value: 'D' },
              { label: '周', value: 'W' },
              { label: '月', value: 'M' },
            ]}
          />
          <Segmented
            value={preset}
            options={RANGE_OPTS}
            onChange={(v) => setPreset(v as RangePreset)}
          />
          {preset === 'custom' ? (
            <DatePicker.RangePicker
              value={customRange}
              onChange={(v) => setCustomRange(v || [null, null])}
            />
          ) : null}
          <Text type="secondary">
            {viewBars.length
              ? `${viewBars[0].date} → ${viewBars[viewBars.length - 1].date}（${viewBars.length}根）`
              : '无数据'}
          </Text>
        </Space>

        <KLineChart bars={viewBars} />

        {lastInd >= 0 && ind ? (
          <Row gutter={[12, 8]} style={{ marginTop: 12 }}>
            {[
              ['DIF', ind.dif[lastInd].toFixed(3)],
              ['DEA', ind.dea[lastInd].toFixed(3)],
              ['MACD柱', ind.hist[lastInd].toFixed(3)],
              ['K', ind.k[lastInd].toFixed(1)],
              ['D', ind.d[lastInd].toFixed(1)],
              ['J', ind.j[lastInd].toFixed(1)],
            ].map(([k, v]) => (
              <Col key={k} xs={8} sm={4}>
                <Text type="secondary">{k}</Text>
                <div className="ar-mono">{v}</div>
              </Col>
            ))}
          </Row>
        ) : null}
      </Card>

      {rec ? (
        <ScoreProcess
          item={{
            symbol: String(rec.symbol || symbol),
            name: String(rec.name || ''),
            score: rec.score as number | undefined,
            model_version: rec.model_version as string | undefined,
            score_detail: rec.score_detail,
            reasons: rec.reasons,
            risk_notes: rec.risk_notes,
          }}
        />
      ) : symbol ? (
        <Card size="small">
          <Text type="secondary">
            该标的不在最新推荐前 40。打分过程只覆盖当期入选名单；可从推荐榜进入查看完整披露。
          </Text>
        </Card>
      ) : null}

      <Card title="基本面" size="small">
        <Descriptions size="small" column={{ xs: 1, sm: 2, md: 3 }} bordered>
          {fundamentals.map(([k, v]) => (
            <Descriptions.Item key={k} label={k}>
              {v}
            </Descriptions.Item>
          ))}
        </Descriptions>
        {finRows.length ? (
          <Table
            style={{ marginTop: 16 }}
            size="small"
            pagination={false}
            rowKey={(r) => String(r.end_date)}
            dataSource={finRows}
            columns={[
              { title: '报告期', dataIndex: 'end_date', render: (v) => fmtDate(v) },
              { title: '营收', dataIndex: 'revenue', render: (v) => money(v) },
              { title: '净利润', dataIndex: 'n_income', render: (v) => money(v) },
              {
                title: '毛利率',
                dataIndex: 'gross_margin',
                render: (v) => (v != null ? pct(v) : '—'),
              },
              { title: 'ROE', dataIndex: 'roe', render: (v) => (v != null ? pct(v) : '—') },
            ]}
          />
        ) : null}
      </Card>

      <Card title="最近 OHLC" size="small">
        <Table
          size="small"
          pagination={false}
          rowKey={(r) => r.date}
          dataSource={[...viewBars].slice(-12).reverse()}
          columns={
            kind === 'fund'
              ? [
                  { title: '日期', dataIndex: 'date' },
                  { title: '净值', dataIndex: 'close', render: (v) => num(v, 4) },
                  { title: '日增', dataIndex: 'vol', render: (v) => pct(v) },
                ]
              : [
                  { title: '日期', dataIndex: 'date' },
                  { title: '开', dataIndex: 'open', render: (v) => num(v, 3) },
                  { title: '高', dataIndex: 'high', render: (v) => num(v, 3) },
                  { title: '低', dataIndex: 'low', render: (v) => num(v, 3) },
                  { title: '收', dataIndex: 'close', render: (v) => num(v, 3) },
                ]
          }
        />
      </Card>
    </Space>
  )
}
