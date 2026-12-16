import { Button, Card, Col, Row, Space, Table, Typography, message } from 'antd'
import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { money, num, parseJSON } from '../utils/format'

const { Title, Paragraph, Text } = Typography

type SpotItem = {
  symbol: string
  price?: number
  pct_chg?: number
  amount?: number
  extra_json?: unknown
}

export function SpotPage() {
  const nav = useNavigate()
  const [items, setItems] = useState<SpotItem[]>([])
  const [meta, setMeta] = useState('')
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const d = await api<{ items?: SpotItem[]; snap_time?: string; count?: number }>(
        '/spot?asset_class=stock&limit=80',
      )
      const list = d.items || []
      setItems(list)
      setMeta(
        `快照 ${d.snap_time ? new Date(d.snap_time).toLocaleString('zh-CN') : '—'} · ${d.count ?? list.length} 条`,
      )
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const sorted = [...items].sort((a, b) => Number(b.pct_chg || 0) - Number(a.pct_chg || 0))
  const gainers = sorted.slice(0, 15)
  const losers = [...sorted].reverse().slice(0, 15)

  const columns = [
    {
      title: '标的',
      render: (_: unknown, r: SpotItem) => {
        const ex = parseJSON<Record<string, string>>(r.extra_json, {})
        const nm = ex.name || ex['名称'] || ''
        return (
          <>
            <strong>{nm || r.symbol}</strong>
            {nm ? (
              <div>
                <Text type="secondary" className="ar-mono">
                  {r.symbol}
                </Text>
              </div>
            ) : null}
          </>
        )
      },
    },
    { title: '价', dataIndex: 'price', render: (v: unknown) => num(v, 2) },
    {
      title: '涨跌',
      dataIndex: 'pct_chg',
      render: (v: unknown) => {
        const chg = Number(v)
        const cls = chg > 0 ? 'pos' : chg < 0 ? 'neg' : ''
        return (
          <span className={cls}>
            {chg >= 0 ? '+' : ''}
            {Number.isFinite(chg) ? `${chg.toFixed(2)}%` : '—'}
          </span>
        )
      },
    },
    { title: '额', dataIndex: 'amount', render: (v: unknown) => money(v) },
  ]

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head" style={{ display: 'flex', justifyContent: 'space-between' }}>
        <div>
          <Title level={2} style={{ margin: 0 }}>
            盘中快照
          </Title>
          <Paragraph type="secondary" style={{ marginBottom: 0 }}>
            最新 spot_snapshot 批次 · 涨跌榜（研究用）。
          </Paragraph>
        </div>
        <Button onClick={() => void load()} loading={loading}>
          刷新
        </Button>
      </div>
      <Text type="secondary">{meta}</Text>

      {!items.length && !loading ? (
        <Card>
          <Text type="secondary">
            暂无盘中快照。交易时段由 scheduler 入队 intraday_spot，也可在同步中心手动触发。
          </Text>
        </Card>
      ) : (
        <Row gutter={[16, 16]}>
          <Col xs={24} md={12}>
            <Card title="涨幅榜" size="small">
              <Table
                rowKey="symbol"
                size="small"
                loading={loading}
                pagination={false}
                dataSource={gainers}
                columns={columns}
                onRow={(r) => ({
                  onClick: () => nav(`/detail/${encodeURIComponent(r.symbol)}`),
                  style: { cursor: 'pointer' },
                })}
              />
            </Card>
          </Col>
          <Col xs={24} md={12}>
            <Card title="跌幅榜" size="small">
              <Table
                rowKey="symbol"
                size="small"
                loading={loading}
                pagination={false}
                dataSource={losers}
                columns={columns}
                onRow={(r) => ({
                  onClick: () => nav(`/detail/${encodeURIComponent(r.symbol)}`),
                  style: { cursor: 'pointer' },
                })}
              />
            </Card>
          </Col>
        </Row>
      )}
    </Space>
  )
}
