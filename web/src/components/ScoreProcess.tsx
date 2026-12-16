import { Card, Col, Row, Space, Statistic, Table, Tag, Typography } from 'antd'
import { FORMULA } from '../utils/formulas'
import { num, parseJSON, pct } from '../utils/format'

const { Text, Paragraph } = Typography

type Rec = {
  symbol: string
  name?: string
  score?: number
  model_version?: string
  score_detail?: unknown
  reasons?: unknown
  risk_notes?: unknown
}

type Props = { item: Rec | null }

function fmtZ(v: unknown) {
  return v == null || Number.isNaN(Number(v)) ? '—' : Number(v).toFixed(3)
}

export function ScoreProcess({ item }: Props) {
  if (!item) {
    return (
      <Card title="打分过程" size="small">
        <Text type="secondary">选择左侧一行查看过程。</Text>
      </Card>
    )
  }

  const detail = parseJSON<Record<string, unknown>>(item.score_detail, {})
  const process = (detail.process || []) as Record<string, unknown>[]
  const raw = (detail.raw || {}) as Record<string, unknown>
  const disclose = (detail.disclose || {}) as Record<string, unknown>
  const reasons = parseJSON<string[]>(item.reasons, [])
  const risks = parseJSON<string[]>(item.risk_notes, [])
  const sum = process.reduce((acc, p) => acc + Number(p.contrib || 0), 0)
  const covered = process.filter((p) => p.present !== false).length
  const conf = typeof detail.confidence === 'number' ? detail.confidence : null

  const neut = disclose.score_neutral ?? raw.score_neutral
  const expo = disclose.industry_exposure ?? raw.industry_exposure
  const zNeut = disclose.z_val_neutral ?? (detail.z as Record<string, unknown> | undefined)?.val
  const zMkt = disclose.z_val_mkt ?? raw.z_val_mkt

  return (
    <Card
      title={
        <Space>
          <span>{item.name}</span>
          <Text type="secondary" className="ar-mono">
            {item.symbol}
          </Text>
        </Space>
      }
      size="small"
    >
      <Paragraph type="secondary" style={{ marginBottom: 8 }}>
        综合分 <Text strong>{num(item.score, 3)}</Text> = Σ贡献 {sum.toFixed(3)}
        {conf != null ? ` · 置信度 ${Math.round(conf * 100)}%` : ''} · {covered}/{process.length || '—'} 维有输入 ·{' '}
        {item.model_version || String(detail.model || '')}
      </Paragraph>
      <Paragraph type="secondary" style={{ fontSize: 12 }}>
        rules-v4：估值行业+市值中性；质量/成长申万一级；动量/流动/风险全市场 z；权重滚动 ICIR。综合分 = Σ(w×z)，不是涨跌预测。
      </Paragraph>

      {(neut != null || expo != null || zNeut != null || zMkt != null) && (
        <>
          <Text strong>行业中性 vs 择时暴露</Text>
          <Paragraph type="secondary" style={{ fontSize: 12 }}>
            排序用行业中性分；行业择时暴露 = 估值全市场 z − 行业中性 z。
          </Paragraph>
          <Row gutter={[8, 8]} style={{ marginBottom: 12 }}>
            {neut != null ? (
              <Col span={12}>
                <Statistic title="行业中性综合分" value={fmtZ(neut)} />
              </Col>
            ) : null}
            {expo != null ? (
              <Col span={12}>
                <Statistic title="行业择时暴露" value={fmtZ(expo)} />
              </Col>
            ) : null}
            {zNeut != null ? (
              <Col span={12}>
                <Statistic title="估值中性 z" value={fmtZ(zNeut)} />
              </Col>
            ) : null}
            {zMkt != null ? (
              <Col span={12}>
                <Statistic title="估值全市场 z" value={fmtZ(zMkt)} />
              </Col>
            ) : null}
          </Row>
        </>
      )}

      {process.length ? (
        <Table
          size="small"
          pagination={false}
          rowKey={(_, i) => String(i)}
          dataSource={process}
          columns={[
            {
              title: '维度与公式',
              render: (_, p) => (
                <>
                  <div>{String(p.dim || p.name || p.key || '—')}</div>
                  <Text type="secondary" style={{ fontSize: 11 }}>
                    {FORMULA[String(p.key || '')] || FORMULA[String(p.dim || '')] || '贡献 = 权重 × z'}
                  </Text>
                </>
              ),
            },
            {
              title: '权重',
              width: 72,
              render: (_, p) => pct(Number(p.weight || 0) * 100),
            },
            {
              title: 'z',
              width: 72,
              render: (_, p) => (p.z == null ? '—' : Number(p.z).toFixed(3)),
            },
            {
              title: '贡献',
              width: 80,
              render: (_, p) => {
                const c = Number(p.contrib || 0)
                return (
                  <span className={c >= 0 ? 'pos' : 'neg'}>
                    {c >= 0 ? '+' : ''}
                    {c.toFixed(3)}
                  </span>
                )
              },
            },
          ]}
        />
      ) : (
        <Text type="secondary">旧快照没有过程明细，请点「重新推荐」。</Text>
      )}

      <div style={{ marginTop: 12 }}>
        <Text strong>结论 </Text>
        {reasons.length
          ? reasons.map((r) => (
              <Tag color="success" key={r}>
                {r}
              </Tag>
            ))
          : '—'}
      </div>
      <div style={{ marginTop: 8 }}>
        <Text strong>风险 </Text>
        {risks.length
          ? risks.map((r) => (
              <Tag color="warning" key={r}>
                {r}
              </Tag>
            ))
          : '—'}
      </div>
    </Card>
  )
}
