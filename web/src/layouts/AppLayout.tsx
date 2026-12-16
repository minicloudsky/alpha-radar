import {
  BarChartOutlined,
  CloudSyncOutlined,
  DashboardOutlined,
  FundOutlined,
  LineChartOutlined,
  StockOutlined,
  WalletOutlined,
} from '@ant-design/icons'
import { Layout, Menu } from 'antd'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'

const { Sider, Content } = Layout

const items = [
  { key: '/', icon: <DashboardOutlined />, label: '概览' },
  { key: '/rec', icon: <FundOutlined />, label: '推荐榜' },
  { key: '/universe', icon: <StockOutlined />, label: '全市场' },
  { key: '/detail', icon: <LineChartOutlined />, label: '行情与基本面' },
  { key: '/spot', icon: <BarChartOutlined />, label: '盘中快照' },
  { key: '/portfolio', icon: <WalletOutlined />, label: '模拟持仓' },
  { key: '/sync', icon: <CloudSyncOutlined />, label: '数据同步' },
]

export function AppLayout() {
  const nav = useNavigate()
  const loc = useLocation()
  const selected =
    items.find((i) => (i.key === '/' ? loc.pathname === '/' : loc.pathname.startsWith(i.key)))?.key ||
    '/'

  return (
    <Layout className="ar-layout">
      <Sider breakpoint="lg" collapsedWidth={64} width={220} className="ar-sider" theme="dark">
        <div className="ar-brand">
          <span className="ar-mark">α</span>
          <div>
            <strong>Alpha Radar</strong>
            <em>投研工作台</em>
          </div>
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selected]}
          items={items}
          onClick={({ key }) => nav(key)}
        />
        <p className="ar-disclaimer">研究输出，不构成投资建议。</p>
      </Sider>
      <Layout>
        <Content className="ar-content">
          <Outlet />
        </Content>
      </Layout>
    </Layout>
  )
}
