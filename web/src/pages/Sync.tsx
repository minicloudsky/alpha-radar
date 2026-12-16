import {
  Button,
  Card,
  Col,
  Form,
  Input,
  Progress,
  Row,
  Space,
  Table,
  Tag,
  Typography,
  message,
  Modal,
} from 'antd'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { fmtDate, num } from '../utils/format'

const { Title, Paragraph, Text } = Typography

type Job = {
  job_id: string
  job_type: string
  status: string
  progress?: number
  message?: string
  updated_at?: string
  created_by?: string
  error_detail?: string
}

const QUICK_JOBS: { type: string; label: string; payload?: Record<string, unknown> }[] = [
  { type: 'analyze_daily', label: '日终分析', payload: { limit: 0, asset_classes: ['stock', 'etf', 'fund'] } },
  { type: 'intraday_spot', label: '盘中快照' },
  { type: 'manual_sync', label: '证券主数据', payload: { datasets: ['instruments'] } },
  { type: 'financials', label: '财务', payload: { fill_debt: true, debt_limit: 150 } },
  { type: 'debt_fill', label: '负债率补齐', payload: { limit: 800 } },
  { type: 'fund_nav', label: '基金净值', payload: { limit: 40 } },
  { type: 'factor_compute', label: '因子截面', payload: { limit: 400, lookback_days: 120, step: 5 } },
  { type: 'factor_ic', label: '因子 IC', payload: { horizon: 20, lookback_days: 120 } },
  {
    type: 'paper_backtest',
    label: '纸面回测',
    payload: (() => {
      const d = new Date()
      d.setFullYear(d.getFullYear() - 3)
      return { limit: 400, top_n: 40, cost_bps: 20, max_per_industry: 3, start_date: d.toISOString().slice(0, 10) }
    })(),
  },
  { type: 'ml_train', label: 'LGB 训练', payload: { horizon: 20, purge_days: 20 } },
  { type: 'ml_score', label: 'LGB 打分', payload: { top_n: 40 } },
  { type: 'factor_sandbox', label: '因子沙箱', payload: { horizon: 20, min_mean_ic: 0.02, min_icir: 0.3 } },
  { type: 'research_export', label: 'Qlib 导出', payload: { horizon: 20 } },
]

function statusColor(s: string) {
  if (s === 'success') return 'success'
  if (s === 'failed') return 'error'
  if (s === 'cancelled') return 'default'
  if (s === 'running') return 'processing'
  return 'warning'
}

function parseJobFraction(msg?: string) {
  const m = String(msg || '').match(/(\d+)\s*\/\s*(\d+)/)
  if (!m) return null
  return { done: Number(m[1]), total: Number(m[2]) }
}

export function SyncPage() {
  const [cov, setCov] = useState<Record<string, unknown>>({})
  const [active, setActive] = useState<Job[]>([])
  const [jobs, setJobs] = useState<Job[]>([])
  const [meta, setMeta] = useState<Record<string, unknown>>({})
  const [token, setToken] = useState(() => localStorage.getItem('AR_API_TOKEN') || '')
  const [factorCov, setFactorCov] = useState<Record<string, unknown>>({})
  const timer = useRef<number | null>(null)
  const [form] = Form.useForm()

  const load = useCallback(async () => {
    try {
      const [prog, jobList, dash] = await Promise.all([
        api<{
          coverage?: Record<string, unknown>
          active_jobs?: Job[]
          bars_fetch_workers?: unknown
          sync_replicas?: unknown
        }>('/sync/progress'),
        api<{ items?: Job[] }>('/sync/jobs?page_size=20'),
        api<Record<string, unknown>>('/dashboard').catch(() => ({} as Record<string, unknown>)),
      ])
      setCov(prog.coverage || {})
      setActive(prog.active_jobs || [])
      setMeta({ workers: prog.bars_fetch_workers, replicas: prog.sync_replicas })
      setJobs(jobList.items || [])
      setFactorCov({
        dv: dash['dv_ttm_count'],
        basic: dash['daily_basic_latest_count'],
        asof: dash['daily_basic_asof'],
        debt: dash['debt_to_asset_count'],
        fin: dash['financials_latest_count'],
        listDate: dash['list_date_count'],
        instruments: dash['instruments'],
        noBars: dash['no_bars_count'],
      })
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    void load()
    timer.current = window.setInterval(() => void load(), 3000)
    return () => {
      if (timer.current) window.clearInterval(timer.current)
    }
  }, [load])

  async function enqueue(jobType: string, payload: Record<string, unknown> = {}) {
    try {
      await api('/sync/jobs', {
        method: 'POST',
        body: JSON.stringify({ job_type: jobType, payload, created_by: 'web' }),
      })
      message.success(`已入队 ${jobType}`)
      await load()
    } catch (e) {
      message.error(e instanceof Error ? e.message : String(e))
    }
  }

  async function cancelJob(jobId: string) {
    Modal.confirm({
      title: `取消任务 ${jobId.slice(0, 8)}…？`,
      onOk: async () => {
        await api(`/sync/jobs/${jobId}/cancel`, {
          method: 'POST',
          body: JSON.stringify({ reason: 'cancelled by web' }),
        })
        await load()
      },
    })
  }

  const align = cov.stock_list_align_pct == null ? null : Number(cov.stock_list_align_pct)
  const runningN = active.filter((j) => j.status === 'running').length

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head">
        <Title level={2} style={{ margin: 0 }}>
          数据同步
        </Title>
        <Paragraph type="secondary" style={{ marginBottom: 0 }}>
          覆盖率、进行中任务、快捷入队与手动同步。
        </Paragraph>
      </div>

      <Card title="API Token（可选）" size="small">
        <Space.Compact style={{ width: '100%', maxWidth: 480 }}>
          <Input.Password
            placeholder="Bearer token → localStorage.AR_API_TOKEN"
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
          <Button
            type="primary"
            onClick={() => {
              const v = token.trim()
              if (v) localStorage.setItem('AR_API_TOKEN', v)
              else localStorage.removeItem('AR_API_TOKEN')
              message.success(v ? '已保存 Token' : '已清除 Token')
            }}
          >
            保存
          </Button>
        </Space.Compact>
      </Card>

      <Row gutter={[12, 12]}>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="上市日对齐">
            <div style={{ fontSize: 28, fontWeight: 600 }}>{align == null ? '—' : `${align.toFixed(1)}%`}</div>
            {align != null ? <Progress percent={Math.min(100, align)} showInfo={false} strokeColor="#14b8a6" /> : null}
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="未对齐 / 无日线">
            <div style={{ fontSize: 28, fontWeight: 600 }}>{cov.stock_gap_count == null ? '—' : num(cov.stock_gap_count, 0)}</div>
            <Text type="secondary">无日线 {cov.stock_no_bars == null ? '—' : num(cov.stock_no_bars, 0)}</Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="日线库（约）">
            <div style={{ fontSize: 28, fontWeight: 600 }}>
              {cov.daily_bars_rows_approx == null && cov.daily_bars_rows == null
                ? '—'
                : num(cov.daily_bars_rows_approx ?? cov.daily_bars_rows, 0)}
            </div>
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="并行 · 拉数">
            <div style={{ fontSize: 28, fontWeight: 600 }}>
              {runningN}/{String(meta.replicas ?? '—')}
            </div>
            <Text type="secondary">workers={String(meta.workers ?? '—')}</Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="股息 dv_ttm">
            <div style={{ fontSize: 28, fontWeight: 600 }}>
              {factorCov.dv == null ? '—' : `${factorCov.dv}/${factorCov.basic ?? '—'}`}
            </div>
            <Text type="secondary">
              {factorCov.asof ? `截面 ${String(factorCov.asof)}` : '最佳覆盖截面'}
            </Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="负债率截面">
            <div style={{ fontSize: 28, fontWeight: 600 }}>
              {factorCov.debt == null ? '—' : `${factorCov.debt}/${factorCov.fin ?? '—'}`}
            </div>
            <Text type="secondary">最新财报期</Text>
          </Card>
        </Col>
        <Col xs={24} sm={12} md={6}>
          <Card size="small" title="上市日 list_date">
            <div style={{ fontSize: 28, fontWeight: 600 }}>
              {factorCov.listDate == null
                ? '—'
                : `${factorCov.listDate}/${factorCov.instruments ?? '—'}`}
            </div>
            <Text type="secondary">无日线 {factorCov.noBars == null ? '—' : num(factorCov.noBars, 0)}</Text>
          </Card>
        </Col>
      </Row>

      <Card title="进行中" size="small">
        {active.length ? (
          <Space direction="vertical" style={{ width: '100%' }}>
            {active.map((j) => {
              const frac = parseJobFraction(j.message)
              const pctVal =
                frac && frac.total ? Math.round((100 * frac.done) / frac.total) : j.progress ?? 0
              return (
                <Card key={j.job_id} size="small" type="inner">
                  <Space style={{ width: '100%', justifyContent: 'space-between' }}>
                    <strong>{j.job_type}</strong>
                    <Tag color={statusColor(j.status)}>{j.status}</Tag>
                  </Space>
                  <Paragraph type="secondary" style={{ margin: '8px 0' }}>
                    {(j.message || '等待中…').slice(0, 160)}
                  </Paragraph>
                  <Progress percent={pctVal} size="small" />
                </Card>
              )
            })}
          </Space>
        ) : (
          <Text type="secondary">当前没有进行中的同步任务。</Text>
        )}
      </Card>

      <Card title="快捷任务" size="small">
        <Space wrap>
          {QUICK_JOBS.map((j) => (
            <Button key={j.type} onClick={() => void enqueue(j.type, j.payload || {})}>
              {j.label}
            </Button>
          ))}
        </Space>
      </Card>

      <Card title="手动同步" size="small">
        <Form
          form={form}
          layout="vertical"
          initialValues={{ datasets: 'daily_bars' }}
          onFinish={(values) => {
            const payload: Record<string, unknown> = {
              datasets: String(values.datasets || '')
                .split(/[,\s]+/)
                .filter(Boolean),
              force: !!values.force,
            }
            if (values.symbols) {
              payload.symbols = String(values.symbols)
                .split(/[,\s]+/)
                .filter(Boolean)
            }
            if (values.start_date) payload.start_date = values.start_date
            if (values.end_date) payload.end_date = values.end_date
            if (values.limit) payload.limit = Number(values.limit)
            void enqueue('manual_sync', payload)
          }}
        >
          <Row gutter={12}>
            <Col xs={24} md={8}>
              <Form.Item name="datasets" label="datasets" rules={[{ required: true }]}>
                <Input placeholder="daily_bars,instruments" />
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="symbols" label="symbols">
                <Input placeholder="可选，空格/逗号分隔" />
              </Form.Item>
            </Col>
            <Col xs={12} md={4}>
              <Form.Item name="start_date" label="start">
                <Input placeholder="YYYY-MM-DD" />
              </Form.Item>
            </Col>
            <Col xs={12} md={4}>
              <Form.Item name="end_date" label="end">
                <Input placeholder="YYYY-MM-DD" />
              </Form.Item>
            </Col>
          </Row>
          <Space>
            <Form.Item name="limit" label="limit" style={{ marginBottom: 0 }}>
              <Input style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="force" valuePropName="checked" style={{ marginBottom: 0, marginTop: 30 }}>
              <Button htmlType="submit" type="primary">
                提交 manual_sync
              </Button>
            </Form.Item>
          </Space>
        </Form>
      </Card>

      <Card title="最近任务" size="small">
        <Table
          rowKey="job_id"
          size="small"
          dataSource={jobs}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: '类型', dataIndex: 'job_type' },
            {
              title: '状态',
              dataIndex: 'status',
              render: (v) => <Tag color={statusColor(String(v))}>{String(v)}</Tag>,
            },
            {
              title: '进度',
              render: (_, j) => {
                const frac = parseJobFraction(j.message)
                const pctVal =
                  frac && frac.total ? Math.round((100 * frac.done) / frac.total) : j.progress ?? 0
                return <Progress percent={pctVal} size="small" style={{ width: 120 }} />
              },
            },
            {
              title: '摘要',
              dataIndex: 'message',
              ellipsis: true,
              render: (v) => String(v || '').slice(0, 88),
            },
            {
              title: '更新',
              dataIndex: 'updated_at',
              render: (v) => `${fmtDate(v)} ${String(v || '').slice(11, 19)}`,
            },
            {
              title: '',
              width: 80,
              render: (_, j) =>
                j.status === 'pending' || j.status === 'running' ? (
                  <Button size="small" danger onClick={() => void cancelJob(j.job_id)}>
                    取消
                  </Button>
                ) : null,
            },
          ]}
        />
      </Card>
    </Space>
  )
}
