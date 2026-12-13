import { Route, Routes } from 'react-router'
import { ComingPage } from '@/components/layout/coming-page'
import { NotFoundPage } from '@/routes/not-found'

export default function TechnicianRoutes() {
  return (
    <Routes>
      <Route
        index
        element={
          <ComingPage title="My jobs">
            Here you will see the jobs that are assigned to you.
          </ComingPage>
        }
      />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
