import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { TechnicianJob } from './job'
import { Jobs } from './jobs'
import { TechnicianProfile } from './profile'

export default function TechnicianRoutes() {
  return (
    <Routes>
      <Route index element={<Jobs />} />
      <Route path="jobs/:jobId" element={<TechnicianJob />} />
      <Route path="profile" element={<TechnicianProfile />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
