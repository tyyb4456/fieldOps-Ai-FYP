import { Route, Routes } from 'react-router'
import { NotFoundPage } from '@/routes/not-found'
import { Asset } from './asset'
import { Assets } from './assets'
import { Catalog } from './catalog'
import { Customer } from './customer'
import { Customers } from './customers'
import { SetupHome } from './home'
import { Invitations } from './invitations'
import { Technician } from './technician'
import { Technicians } from './technicians'

export default function SetupRoutes() {
  return (
    <Routes>
      <Route index element={<SetupHome />} />
      <Route path="skills" element={<Catalog kind="skills" />} />
      <Route path="regions" element={<Catalog kind="regions" />} />
      <Route path="asset-types" element={<Catalog kind="asset-types" />} />
      <Route path="technicians" element={<Technicians />} />
      <Route path="technicians/:technicianId" element={<Technician />} />
      <Route path="customers" element={<Customers />} />
      <Route path="customers/:customerId" element={<Customer />} />
      <Route path="assets" element={<Assets />} />
      <Route path="assets/:assetId" element={<Asset />} />
      <Route path="invitations" element={<Invitations />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
