import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AppLayout } from './components/AppLayout'
import { ErrorBoundary } from './components/ErrorBoundary'
import { ExpiryExplorerPage } from './pages/ExpiryExplorerPage'
import { InventoryExplorerPage } from './pages/InventoryExplorerPage'
import { OverviewPage } from './pages/OverviewPage'
import { PlaceholderPage } from './pages/PlaceholderPage'
import { ProcurementExplorerPage } from './pages/ProcurementExplorerPage'
import { StockRescueExplorerPage } from './pages/StockRescueExplorerPage'
import { StockoutExplorerPage } from './pages/StockoutExplorerPage'
import { DecisionIntelligencePage } from './pages/DecisionIntelligencePage'
import { TransferApprovalsPage } from './pages/TransferApprovalsPage'
import { EvaluationLabPage } from './pages/EvaluationLabPage'
import { DemoCenterPage } from './pages/DemoCenterPage'
import { CrisisLabPage } from './pages/CrisisLabPage'

export default function App() {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        <Routes>
          <Route element={<AppLayout />}>
            <Route index element={<OverviewPage />} />
            <Route path="/demo-center" element={<DemoCenterPage />} />
            <Route path="/inventory" element={<InventoryExplorerPage />} />
            <Route path="/stockouts" element={<StockoutExplorerPage />} />
            <Route path="/expiry" element={<ExpiryExplorerPage />} />
            <Route path="/transfers" element={<StockRescueExplorerPage />} />
            <Route path="/transfer-approvals" element={<TransferApprovalsPage />} />
            <Route path="/evaluation-lab" element={<EvaluationLabPage />} />
            <Route path="/procurement" element={<ProcurementExplorerPage />} />
            <Route path="/crisis-lab" element={<CrisisLabPage />} />
            <Route path="/assistant" element={<DecisionIntelligencePage />} />
            <Route path="/settings" element={<PlaceholderPage title="Settings" description="Review API and synthetic dataset configuration." />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </ErrorBoundary>
  )
}
