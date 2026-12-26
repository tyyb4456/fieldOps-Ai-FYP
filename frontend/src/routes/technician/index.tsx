import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { OriginalDocument } from '@/routes/knowledge/original'
import { TechnicianJob } from './job'
import { Jobs } from './jobs'
import { TechnicianKnowledge } from './knowledge'
import { TechnicianProfile } from './profile'

export default function TechnicianRoutes() {
  return (
    <Routes>
      <Route index element={<Jobs />} />
      <Route path="jobs/:jobId" element={<TechnicianJob />} />
      <Route path="knowledge" element={<TechnicianKnowledge />} />
      <Route
        path="knowledge/:documentId/versions/:versionId/original"
        element={<OriginalDocument area="technician" />}
      />
      <Route path="profile" element={<TechnicianProfile />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
