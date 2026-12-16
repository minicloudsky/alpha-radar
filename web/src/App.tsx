import { Navigate, Route, Routes } from 'react-router-dom'
import { HashRedirect } from './HashRedirect'
import { AppLayout } from './layouts/AppLayout'
import { DashboardPage } from './pages/Dashboard'
import { DetailPage } from './pages/Detail'
import { PortfolioPage } from './pages/Portfolio'
import { RecommendationsPage } from './pages/Recommendations'
import { SpotPage } from './pages/Spot'
import { SyncPage } from './pages/Sync'
import { UniversePage } from './pages/Universe'

export default function App() {
  return (
    <>
      <HashRedirect />
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path="rec" element={<RecommendationsPage />} />
          <Route path="universe" element={<UniversePage />} />
          <Route path="detail" element={<DetailPage />} />
          <Route path="detail/:symbol" element={<DetailPage />} />
          <Route path="spot" element={<SpotPage />} />
          <Route path="portfolio" element={<PortfolioPage />} />
          <Route path="sync" element={<SyncPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  )
}
