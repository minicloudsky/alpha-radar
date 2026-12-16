import { Alert, Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd'
import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/client'
import { LineChart } from '../components/LineChart'
import { fmtDate, pct } from '../utils/format'

const { Title, Text, Paragraph } = Typography

type Dash = Record<string, unknown>

export function DashboardPage() {
  const [dash, setDash] = useState<Dash | null>(null)
  const [doctor, setDoctor] = useState<Record<string, unknown> | null>(null)
  const [ic, setIc] = useState<Record<string, unknown> | null>(null)
  const [bt, setBt] = useState<Record<string, unknown> | null>(null)
  const [rs, setRs] = useState<Record<string, unknown> | null>(null)
  const [err, setErr] = useState('')

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const d = await api<Dash>('/dashboard')
        if (!cancelled) setDash(d)
        try {
          const latest = await api<{ report?: Record<string, unknown> }>('/doctor/latest')
          let report = latest.report || (latest as Record<string, unknown>)
          if (typeof report === 'string') {
            try {
              report = JSON.parse(report)
            } catch {
              /* keep */
            }
          }
          if (!cancelled) setDoctor(report as Record<string, unknown>)
        } catch {
          /* optional */
        }
        try {
          const icData = await api<Record<string, unknown>>('/factors/ic-summary?horizon=20&lookback=120')
          if (!cancelled) setIc(icData)
        } catch {
          /* optional */
        }
        try {
          const btData = await api<Record<string, unknown>>('/backtests/latest')
          if (!cancelled) setBt(btData)
        } catch {
          /* optional */
        }
        try {
          const rsData = await api<Record<string, unknown>>('/research/latest')
          if (!cancelled) setRs(rsData)
        } catch {
          /* optional */
        }
      } catch (e) {
        if (!cancelled) setErr(e instanceof Error ? e.message : String(e))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  const stats = [
    ['股票', dash?.instruments],
    ['日线', dash?.daily_bars_count],
    ['日线截止', fmtDate(dash?.daily_bars_max_date)],
    ['ETF', dash?.etf_count],
    ['场外基金', dash?.open_fund_count],
    ['净值', dash?.fund_nav_count],
    ['推荐条数', dash?.recommendation_count],
    ['推荐日', fmtDate(dash?.recommendation_max_date)],
    [
      '股息 dv_ttm',
      dash?.dv_ttm_count != null
        ? `${dash.dv_ttm_count}/${dash.daily_basic_latest_count ?? '—'}${dash.daily_basic_asof ? ` @${dash.daily_basic_asof}` : ''}`
        : null,
    ],
    ['负债率截面', dash?.debt_to_asset_count != null ? `${dash.debt_to_asset_count}/${dash.financials_latest_count ?? '—'}` : null],
    [
      '上市日',
      dash?.list_date_count != null ? `${dash.list_date_count}/${dash.instruments ?? '—'}` : null,
    ],
    ['无日线', dash?.no_bars_count],
  ] as const

  const gaps = (doctor?.hist_gaps || {}) as Record<string, unknown>
  const level = String(doctor?.level || '—')
  const warnings = (doctor?.warnings || []) as string[]
  const factors = ((ic?.factors || []) as Record<string, unknown>[]).slice(0, 8)
  const m = (bt?.metrics || {}) as Record<string, unknown>
  const ml = (rs?.ml || {}) as Record<string, unknown>
  const sb = (rs?.sandbox || {}) as Record<string, unknown>
  const qe = (rs?.qlib_export || {}) as Record<string, unknown>
  const notify = (dash?.notify || {}) as Record<string, unknown>
  const yearly = (m.yearly_returns || {}) as Record<string, number>
  const regime = (m.regime_returns || {}) as Record<string, { years?: number; avg_return?: number }>
  const navSeries = useMemo(() => {
    const nav = (bt?.nav || []) as { trade_date?: string; nav?: number; benchmark_nav?: number }[]
    return nav.map((x) => ({
      date: String(x.trade_date || ''),
      value: Number(x.nav),
      value2: x.benchmark_nav != null ? Number(x.benchmark_nav) : null,
    }))
  }, [bt])

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head">
        <Title level={2} style={{ margin: 0 }}>
          数据概览
        </Title>
        <Paragraph type="secondary" style={{ marginBottom: 0 }}>
          水位、体检与最近一次推荐覆盖。
        </Paragraph>
      </div>

      {err ? <Alert type="error" message={err} showIcon /> : null}

      <Row gutter={[12, 12]}>
        {stats.map(([k, v]) => (
          <Col xs={12} sm={8} md={6} lg={3} key={k}>
            <Card size="small">
              <Statistic title={k} value={v == null ? '—' : String(v)} />
            </Card>
          </Col>
        ))}
      </Row>

      <Card size="small" title="推送通道（P3）">
        <Space wrap>
          <Tag color={notify.feishu_configured ? 'success' : 'default'}>
            飞书 Webhook {notify.feishu_configured ? '已配置' : '未配置'}
          </Tag>
          <Tag color={notify.smtp_configured ? 'success' : 'default'}>
            邮件 SMTP {notify.smtp_configured ? '已配置' : '未配置'}
          </Tag>
          <Text type="secondary">设 FEISHU_WEBHOOK_URL / SMTP_* 后 analyze/doctor 会钩子推送</Text>
        </Space>
      </Card>

      <Card
        title={
          <Space>
            体检
            <Tag color={level === 'green' ? 'success' : 'warning'}>{level}</Tag>
          </Space>
        }
      >
        <Text type="secondary">
          覆盖 {String(doctor?.daily_bars_symbols_on_max_date ?? '—')} / {String(doctor?.instruments ?? '—')}{' '}
          只股票有最新日线
        </Text>
        {gaps.stock_coverage_pct != null ? (
          <Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 8 }}>
            日历覆盖 {String(gaps.stock_coverage_pct)}%
            {gaps.stock_list_align_pct != null ? ` · 上市对齐 ${String(gaps.stock_list_align_pct)}%` : ''} · 缺口&gt;5日{' '}
            {String(gaps.stock_gap_count ?? '—')} · 无K线 {String(gaps.stock_no_bars ?? '—')}
          </Paragraph>
        ) : null}
        {warnings.length ? (
          <ul>
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        ) : (
          <Paragraph style={{ marginBottom: 0 }}>未发现覆盖告警。</Paragraph>
        )}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card title="因子 IC 摘要" size="small">
            <Text type="secondary">horizon={String(ic?.horizon ?? 20)} · 研究用 Rank IC</Text>
            <Table
              style={{ marginTop: 12 }}
              size="small"
              pagination={false}
              rowKey={(r) => String(r.factor_code || r.name)}
              dataSource={factors}
              columns={[
                {
                  title: '因子',
                  render: (_, r) => (
                    <>
                      {String(r.name || r.factor_code)}
                      <div>
                        <Text type="secondary" className="ar-mono" style={{ fontSize: 12 }}>
                          {String(r.factor_code)}
                        </Text>
                      </div>
                    </>
                  ),
                },
                {
                  title: 'Mean IC',
                  dataIndex: 'mean_ic',
                  render: (v) => (v == null ? '—' : Number(v).toFixed(3)),
                },
                {
                  title: 'ICIR',
                  dataIndex: 'icir',
                  render: (v) => (v == null ? '—' : Number(v).toFixed(2)),
                },
                {
                  title: '胜率',
                  dataIndex: 'hit_rate',
                  render: (v) => (v == null ? '—' : pct(Number(v) * 100)),
                },
                { title: 'N', dataIndex: 'n' },
              ]}
              locale={{ emptyText: '暂无 IC' }}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card title="纸面回测 Tear Sheet" size="small">
            {bt ? (
              <>
                <Text type="secondary">
                  {String(bt.model_version || '')} · {fmtDate(bt.start_date)} → {fmtDate(bt.end_date)} ·{' '}
                  {String(bt.status || '')}
                </Text>
                <Row gutter={[8, 8]} style={{ marginTop: 12 }}>
                  <Col span={6}>
                    <Statistic title="累计" value={m.total_return != null ? pct(Number(m.total_return) * 100) : '—'} />
                  </Col>
                  <Col span={6}>
                    <Statistic title="年化" value={m.ann_return != null ? pct(Number(m.ann_return) * 100) : '—'} />
                  </Col>
                  <Col span={6}>
                    <Statistic
                      title="最大回撤"
                      value={m.max_drawdown != null ? pct(Number(m.max_drawdown) * 100) : '—'}
                    />
                  </Col>
                  <Col span={6}>
                    <Statistic title="夏普" value={m.sharpe != null ? Number(m.sharpe).toFixed(2) : '—'} />
                  </Col>
                </Row>
                {navSeries.length ? <div style={{ marginTop: 12 }}><LineChart series={navSeries} dual height={180} /></div> : null}
                {Object.keys(yearly).length ? (
                  <Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 4 }}>
                    分年：{Object.entries(yearly).map(([y, r]) => `${y} ${pct(Number(r) * 100)}`).join(' · ')}
                  </Paragraph>
                ) : null}
                {regime.bull || regime.bear ? (
                  <Paragraph type="secondary" style={{ marginBottom: 4 }}>
                    牛熊：牛/{regime.bull?.years ?? 0}年均 {pct(Number(regime.bull?.avg_return || 0) * 100)} · 熊/
                    {regime.bear?.years ?? 0}年均 {pct(Number(regime.bear?.avg_return || 0) * 100)}
                  </Paragraph>
                ) : null}
                <Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
                  {String(m.disclaimer || '研究用纸面回测，不构成投资建议。')}
                </Paragraph>
              </>
            ) : (
              <Text type="secondary">尚未运行。可在「数据同步」触发纸面回测。</Text>
            )}
          </Card>
        </Col>
      </Row>

      <Card title="研究旁路" size="small">
        <Text type="secondary">与 rules-v4 主轨隔离</Text>
        <Row gutter={[12, 12]} style={{ marginTop: 12 }}>
          <Col xs={12} md={6}>
            <Statistic title="LGB valid IC" value={ml.rank_ic_valid != null ? Number(ml.rank_ic_valid).toFixed(3) : '—'} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="沙箱通过" value={`${sb.n_passed ?? '—'} / ${sb.n_candidates ?? '—'}`} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="Qlib 行数" value={qe.n_rows != null ? String(qe.n_rows) : '—'} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="Qlib 日期" value={qe.n_dates != null ? String(qe.n_dates) : '—'} />
          </Col>
        </Row>
      </Card>
    </Space>
  )
}
