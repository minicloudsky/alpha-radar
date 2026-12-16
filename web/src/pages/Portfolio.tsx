import { Button, Card, Col, Row, Space, Statistic, Table, Typography, message } from 'antd'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { LineChart } from '../components/LineChart'
import { fmtDate, money, num } from '../utils/format'

const { Title, Paragraph, Text } = Typography

type Position = {
  symbol: string
  name?: string
  asset_class?: string
  qty?: number
  entry_price?: number
  last_price?: number
  pnl?: number
  pnl_pct?: number
  entry_date?: string
}

export function PortfolioPage() {
  const nav = useNavigate()
  const [data, setData] = useState<Record<string, unknown> | null>(null)
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const d = await api<Record<string, unknown>>('/portfolio/sim')
      setData(d)
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
      setData(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  async function fromRecs() {
    try {
      await api('/portfolio/sim/from-recs', {
        method: 'POST',
        body: JSON.stringify({ asset_class: 'stock', top_n: 20, notional: 1000000 }),
      })
      message.success('已按股票 Top20 建仓')
      await load()
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
    }
  }

  const positions = (data?.positions || []) as Position[]
  const equitySeries = useMemo(() => {
    const curve = (data?.equity_curve || []) as { trade_date?: string; equity?: number }[]
    return curve.map((x) => ({ date: String(x.trade_date || ''), value: Number(x.equity) }))
  }, [data])

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head" style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <Title level={2} style={{ margin: 0 }}>
            模拟持仓
          </Title>
          <Paragraph type="secondary" style={{ marginBottom: 0 }}>
            从最新推荐 TopN 等权建仓 · 按最近收盘标记。
          </Paragraph>
        </div>
        <Space>
          <Button type="primary" onClick={() => void fromRecs()}>
            股票 Top20 建仓
          </Button>
          <Button loading={loading} onClick={() => void load()}>
            刷新盈亏
          </Button>
        </Space>
      </div>

      <Row gutter={[12, 12]}>
        {[
          ['权益', money(data?.total_equity)],
          ['市值', money(data?.market_value)],
          ['现金', money(data?.cash)],
          ['成本', money(data?.cost_basis)],
          ['收益', `${Number(data?.return_pct || 0).toFixed(2)}%`],
          ['持仓数', data?.position_count ?? '—'],
        ].map(([k, v]) => (
          <Col xs={12} sm={8} md={4} key={String(k)}>
            <Card size="small">
              <Statistic title={String(k)} value={String(v)} />
            </Card>
          </Col>
        ))}
      </Row>

      <Card title="持仓明细" size="small">
        <Text type="secondary">{String(data?.disclaimer || '')}</Text>
        {equitySeries.length ? (
          <div style={{ marginTop: 12, marginBottom: 12 }}>
            <LineChart series={equitySeries} height={160} />
          </div>
        ) : null}
        <Table
          style={{ marginTop: 12 }}
          rowKey="symbol"
          loading={loading}
          size="middle"
          dataSource={positions}
          pagination={{ pageSize: 20 }}
          locale={{ emptyText: '暂无持仓，点「股票 Top20 建仓」' }}
          onRow={(r) => ({
            onClick: () =>
              nav(`/detail/${encodeURIComponent(r.symbol)}?kind=${r.asset_class || 'stock'}`),
            style: { cursor: 'pointer' },
          })}
          columns={[
            {
              title: '标的',
              render: (_, r) => (
                <>
                  <strong>{r.name || '—'}</strong>
                  <div>
                    <Text type="secondary" className="ar-mono">
                      {r.symbol}
                    </Text>
                  </div>
                </>
              ),
            },
            { title: '数量', dataIndex: 'qty', render: (v) => num(v, 2) },
            { title: '成本', dataIndex: 'entry_price', render: (v) => num(v, 3) },
            { title: '现价', dataIndex: 'last_price', render: (v) => num(v, 3) },
            {
              title: '盈亏',
              render: (_, r) => (
                <span className={Number(r.pnl) >= 0 ? 'pos' : 'neg'}>
                  {money(r.pnl)} ({Number(r.pnl_pct || 0).toFixed(2)}%)
                </span>
              ),
            },
            { title: '建仓日', dataIndex: 'entry_date', render: (v) => fmtDate(v) },
          ]}
        />
      </Card>
    </Space>
  )
}
