import { Alert, Button, Col, Input, Row, Select, Space, Table, Tag, Typography, message } from 'antd'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { ScoreProcess } from '../components/ScoreProcess'
import { fmtDate, num, parseJSON } from '../utils/format'

const { Title, Paragraph, Text } = Typography

type Rec = {
  symbol: string
  name?: string
  asset_class?: string
  score?: number
  model_version?: string
  as_of_date?: string
  score_detail?: unknown
  reasons?: unknown
  risks?: unknown
  tags?: unknown
}

function industryL1Of(item: Rec): string {
  const detail = parseJSON<Record<string, unknown>>(item.score_detail, {})
  const raw = (detail.raw || {}) as Record<string, unknown>
  return String(raw.industry_l1 || detail.industry_l1 || '')
}

function riskOf(item: Rec): string {
  const detail = parseJSON<Record<string, unknown>>(item.score_detail, {})
  return String(detail.risk_level || detail.risk || '')
}

export function RecommendationsPage() {
  const nav = useNavigate()
  const [assetClass, setAssetClass] = useState('stock')
  const [items, setItems] = useState<Rec[]>([])
  const [q, setQ] = useState('')
  const [industry, setIndustry] = useState<string | undefined>()
  const [risk, setRisk] = useState<string | undefined>()
  const [industries, setIndustries] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [lead, setLead] = useState('rules-v4')
  const [rerunStatus, setRerunStatus] = useState('')
  const [rerunBusy, setRerunBusy] = useState(false)
  const [selected, setSelected] = useState<Rec | null>(null)

  useEffect(() => {
    api<{ items?: { name?: string }[] }>('/meta/industries')
      .then((d) => setIndustries((d.items || []).map((x) => x.name || String(x)).filter(Boolean)))
      .catch(() => undefined)
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await api<{ items?: Rec[] }>(
        `/recommendations/latest?asset_class=${assetClass}&limit=40`,
      )
      const list = data.items || []
      setItems(list)
      setLead(
        list[0]
          ? `${list[0].model_version || 'rules'} · 基准日 ${fmtDate(list[0].as_of_date)}`
          : '暂无推荐',
      )
      setSelected((prev) => list.find((r) => r.symbol === prev?.symbol) || list[0] || null)
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [assetClass])

  useEffect(() => {
    void load()
  }, [load])

  const filtered = useMemo(() => {
    const qq = q.trim().toLowerCase()
    return items.filter((r) => {
      if (qq && !`${r.name || ''} ${r.symbol}`.toLowerCase().includes(qq)) return false
      if (industry && industryL1Of(r) !== industry) return false
      if (risk && riskOf(r) !== risk) return false
      return true
    })
  }, [items, q, industry, risk])

  async function rerun() {
    if (rerunBusy) return
    setRerunBusy(true)
    setRerunStatus('正在提交 analyze_daily…')
    try {
      const job = await api<{ job_id: string }>('/sync/jobs', {
        method: 'POST',
        body: JSON.stringify({
          job_type: 'analyze_daily',
          payload: { limit: 0, asset_classes: ['stock', 'etf', 'fund'] },
          created_by: 'web-rec-rerun',
        }),
      })
      const jobId = job.job_id
      setRerunStatus(`已入队 ${String(jobId).slice(0, 8)}…`)
      const started = Date.now()
      while (Date.now() - started < 20 * 60 * 1000) {
        await new Promise((r) => setTimeout(r, 2500))
        const j = await api<{ status?: string; progress?: number; message?: string; error_detail?: string }>(
          `/sync/jobs/${jobId}`,
        )
        const st = j.status || ''
        setRerunStatus(`重算中 ${j.progress ?? 0}% · ${st}${j.message ? ` · ${j.message.slice(0, 80)}` : ''}`)
        if (st === 'success') {
          await load()
          setRerunStatus('重算完成，列表已刷新')
          return
        }
        if (st === 'failed' || st === 'cancelled') {
          setRerunStatus(`重算${st}：${j.error_detail || j.message || ''}`)
          return
        }
      }
      setRerunStatus('重算超时，请到同步中心查看')
    } catch (e) {
      setRerunStatus(`提交失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setRerunBusy(false)
    }
  }

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head" style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <Title level={2} style={{ margin: 0 }}>
            推荐榜
          </Title>
          <Paragraph type="secondary" style={{ marginBottom: 0 }}>
            {lead}
          </Paragraph>
        </div>
        <Space>
          <Select
            value={assetClass}
            style={{ width: 120 }}
            onChange={setAssetClass}
            options={[
              { value: 'stock', label: '股票' },
              { value: 'etf', label: 'ETF' },
              { value: 'fund', label: '基金' },
            ]}
          />
          <Button type="primary" loading={rerunBusy} onClick={() => void rerun()}>
            重新推荐
          </Button>
        </Space>
      </div>

      {rerunStatus ? <Alert type="info" message={rerunStatus} showIcon /> : null}

      <Space wrap>
        <Input allowClear placeholder="筛选名称/代码" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} />
        <Select
          allowClear
          placeholder="申万一级"
          style={{ width: 160 }}
          value={industry}
          onChange={setIndustry}
          options={industries.map((n) => ({ value: n, label: n }))}
        />
        <Select
          allowClear
          placeholder="风险"
          style={{ width: 120 }}
          value={risk}
          onChange={setRisk}
          options={['低', '中', '高', 'low', 'mid', 'high'].map((v) => ({ value: v, label: v }))}
        />
      </Space>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={14}>
          <Table
            rowKey="symbol"
            loading={loading}
            size="middle"
            dataSource={filtered}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            rowClassName={(r) => (r.symbol === selected?.symbol ? 'ant-table-row-selected' : '')}
            onRow={(r) => ({
              onClick: () => setSelected(r),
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
              {
                title: '得分',
                dataIndex: 'score',
                width: 90,
                render: (v) => <span className="ar-mono">{num(v, 2)}</span>,
              },
              { title: '板块', width: 120, render: (_, r) => industryL1Of(r) || '—' },
              {
                title: '风险',
                width: 80,
                render: (_, r) => {
                  const rk = riskOf(r)
                  return rk ? <Tag>{rk}</Tag> : '—'
                },
              },
              {
                title: '',
                width: 80,
                render: (_, r) => (
                  <Button
                    size="small"
                    onClick={(e) => {
                      e.stopPropagation()
                      nav(`/detail/${encodeURIComponent(r.symbol)}?kind=${assetClass}`)
                    }}
                  >
                    详情
                  </Button>
                ),
              },
            ]}
          />
        </Col>
        <Col xs={24} lg={10}>
          <ScoreProcess item={selected} />
        </Col>
      </Row>
    </Space>
  )
}
