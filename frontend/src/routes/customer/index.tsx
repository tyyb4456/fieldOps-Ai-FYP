import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { CustomerComplaint } from './complaint'
import { CustomerComplaints } from './complaints'
import { CustomerHome } from './home'
import { CustomerReport } from './report'
import { NewComplaint } from './new-complaint'

export default function CustomerRoutes() {
  return (
    <Routes>
      <Route index element={<CustomerHome />} />
      <Route path="complaints" element={<CustomerComplaints />} />
      <Route path="complaints/new" element={<NewComplaint />} />
      <Route path="complaints/:complaintId" element={<CustomerComplaint />} />
      <Route path="complaints/:complaintId/reports/:reportId" element={<CustomerReport />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
