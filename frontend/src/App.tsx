import { Navigate, Route, Routes } from 'react-router-dom'
import { RequireAuth } from './auth/RequireAuth'
import { AppLayout } from './layout/AppLayout'
import { Login } from './pages/Login'
import { Overview } from './pages/Overview'
import { PrebillList } from './pages/PrebillList'
import { PrebillReview } from './pages/PrebillReview'
import { Collections } from './pages/Collections'
import { CustomerAccountPage } from './pages/CustomerAccount'
import { Replies } from './pages/Replies'
import { Approvals } from './pages/Approvals'
import { Customers } from './pages/Customers'
import { AuditLogs } from './pages/AuditLogs'
import { Reports } from './pages/Reports'
import { SettingsPage } from './pages/Settings'
import { QualityPage } from './pages/Quality'

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<RequireAuth />}>
        <Route element={<AppLayout />}>
          <Route index element={<Overview />} />
          <Route path="prebill" element={<PrebillList mode="prebill" />} />
          <Route path="prebill/:invoiceId" element={<PrebillReview />} />
          <Route path="collections" element={<Collections />} />
          <Route path="collections/:customerId" element={<CustomerAccountPage />} />
          <Route path="replies" element={<Replies />} />
          <Route path="approvals" element={<Approvals />} />
          <Route path="invoices" element={<PrebillList mode="invoices" />} />
          <Route path="customers" element={<Customers />} />
          <Route path="audit" element={<AuditLogs />} />
          <Route path="reports" element={<Reports />} />
          <Route path="quality" element={<QualityPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Route>
    </Routes>
  )
}
