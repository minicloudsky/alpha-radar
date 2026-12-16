import { Button, Input, Select, Space, Table, Typography, message } from 'antd'
import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { fmtDate } from '../utils/format'

const { Title, Paragraph } = Typography

type Instrument = {
  symbol: string
  name: string
  industry_l1?: string
  industry?: string
  exchange?: string
  list_date?: string
}

export function UniversePage() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [industry, setIndustry] = useState<string | undefined>()
  const [industries, setIndustries] = useState<string[]>([])
  const [items, setItems] = useState<Instrument[]>([])
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const [loading, setLoading] = useState(false)
  const [total, setTotal] = useState(0)

  useEffect(() => {
    api<{ items?: { name?: string }[] }>('/meta/industries')
      .then((d) => {
        const names = (d.items || [])
          .map((x) => x.name || String(x))
          .filter(Boolean)
        setIndustries(names)
      })
      .catch(() => undefined)
  }, [])

  const load = useCallback(
    async (p = page, ps = pageSize) => {
      setLoading(true)
      try {
        const params = new URLSearchParams({
          page: String(p),
          page_size: String(ps),
        })
        if (q.trim()) params.set('q', q.trim())
        if (industry) params.set('industry', industry)
        const data = await api<{ items?: Instrument[]; page?: number; page_size?: number; total?: number }>(
          `/instruments?${params}`,
        )
        const list = data.items || []
        setItems(list)
        setTotal(Number(data.total) || list.length)
      } catch (e) {
        message.error(e instanceof Error ? e.message : String(e))
      } finally {
        setLoading(false)
      }
    },
    [q, industry, page, pageSize],
  )

  useEffect(() => {
    void load(page, pageSize)
  }, [page, pageSize]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <div className="ar-page-head">
        <Title level={2} style={{ margin: 0 }}>
          全市场
        </Title>
        <Paragraph type="secondary" style={{ marginBottom: 0 }}>
          搜索股票 · 按申万一级筛选 · 分页浏览。
        </Paragraph>
      </div>

      <Space wrap>
        <Input
          allowClear
          placeholder="名称 / 代码"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onPressEnter={() => {
            setPage(1)
            void load(1, pageSize)
          }}
          style={{ width: 220 }}
        />
        <Select
          allowClear
          placeholder="申万一级"
          style={{ width: 180 }}
          value={industry}
          onChange={(v) => {
            setIndustry(v)
            setPage(1)
          }}
          options={industries.map((n) => ({ value: n, label: n }))}
        />
        <Button
          type="primary"
          onClick={() => {
            setPage(1)
            void load(1, pageSize)
          }}
        >
          查询
        </Button>
      </Space>

      <Table
        rowKey="symbol"
        loading={loading}
        dataSource={items}
        size="middle"
        onRow={(r) => ({
          onClick: () => nav(`/detail/${encodeURIComponent(r.symbol)}`),
          style: { cursor: 'pointer' },
        })}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: [20, 50, 80, 100],
          onChange: (p, ps) => {
            setPage(p)
            setPageSize(ps)
          },
        }}
        columns={[
          { title: '名称', dataIndex: 'name', render: (v) => <strong>{v}</strong> },
          { title: '代码', dataIndex: 'symbol', className: 'ar-mono' },
          { title: '申万一级', dataIndex: 'industry_l1', render: (v) => v || '—' },
          { title: '二级', dataIndex: 'industry', render: (v) => v || '—' },
          { title: '交易所', dataIndex: 'exchange', render: (v) => v || '—' },
          { title: '上市', dataIndex: 'list_date', render: (v) => fmtDate(v) },
          {
            title: '',
            width: 90,
            render: (_, r) => (
              <Button
                size="small"
                onClick={(e) => {
                  e.stopPropagation()
                  nav(`/detail/${encodeURIComponent(r.symbol)}`)
                }}
              >
                行情
              </Button>
            ),
          },
        ]}
      />
    </Space>
  )
}
