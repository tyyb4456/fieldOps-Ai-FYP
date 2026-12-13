import { Route, Routes } from 'react-router'
import { ComingPage } from '@/components/layout/coming-page'
import { NotFoundPage } from '@/routes/not-found'

export default function AdminRoutes() {
  return (
    <Routes>
      <Route
        index
        element={
          <ComingPage title="Overview">
            Here you will see what waits for a decision and how many complaints are open.
          </ComingPage>
        }
      />
      <Route
        path="reviews"
        element={
          <ComingPage title="Reviews">
            Here you will decide on complaints, technicians, and reports.
          </ComingPage>
        }
      />
      <Route
        path="complaints"
        element={
          <ComingPage title="Complaints">
            Here you will find every complaint of the organization.
          </ComingPage>
        }
      />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
