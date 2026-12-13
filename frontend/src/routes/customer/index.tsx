import { Route, Routes } from 'react-router'
import { ComingPage } from '@/components/layout/coming-page'
import { NotFoundPage } from '@/routes/not-found'

export default function CustomerRoutes() {
  return (
    <Routes>
      <Route
        index
        element={
          <ComingPage title="Home">
            Here you will report a problem and see what needs your answer.
          </ComingPage>
        }
      />
      <Route
        path="complaints"
        element={
          <ComingPage title="Complaints">
            Here you will see your complaints and how they are going.
          </ComingPage>
        }
      />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
