import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { TechnicianJob } from './job'
import { Jobs } from './jobs'

export default function TechnicianRoutes() {
  return (
    <Routes>
      <Route index element={<Jobs />} />
      <Route path="jobs/:jobId" element={<TechnicianJob />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
