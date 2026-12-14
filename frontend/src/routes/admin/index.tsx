import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { AdminComplaint } from './complaint'
import { AdminComplaints } from './complaints'
import { Overview } from './overview'
import { AdminReview } from './review'
import { Reviews } from './reviews'

export default function AdminRoutes() {
  return (
    <Routes>
      <Route index element={<Overview />} />
      <Route path="reviews" element={<Reviews />} />
      <Route path="reviews/:reviewId" element={<AdminReview />} />
      <Route path="complaints" element={<AdminComplaints />} />
      <Route path="complaints/:complaintId" element={<AdminComplaint />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
