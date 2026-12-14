import type {
  Asset,
  CatalogEntry,
  Contact,
  Customer,
  Invitation,
  ListedTechnician,
  Technician,
} from '@/features/admin/setup/queries'
import type { Import, ImportRow } from '@/features/admin/setup/import-queries'
import type { Me } from '@/features/identity/use-me'
import type { TimeOffEntry } from '@/features/time-off/queries'
import type { Schemas } from '@/lib/api/client'
import { openAs } from './customer'
import { answerGet, page } from './server'

/** Made-up setup data as an admin gets it. */

export const openSetup = (
  path = '',
  permissions: Me['permissions'] = ['setup:read', 'setup:manage'],
) => openAs(`/admin/setup${path}`, { roles: ['admin'], accounts: [], permissions })

export const saved = (change: Partial<Schemas['SetupSaved']> = {}) =>
  Response.json({
    id: 'new',
    version: 2,
    change: 'updated',
    warnings: [],
    ...change,
  } satisfies Schemas['SetupSaved'])

export const skill = (change: Partial<CatalogEntry> = {}): CatalogEntry => ({
  id: 'k1',
  code: 'PUMPS',
  name: 'Pumps',
  description: null,
  active: true,
  version: 1,
  ...change,
})

export const ELECTRICAL = skill({ id: 'k2', code: 'ELECTRICAL', name: 'Electrical work' })
export const OLD_SKILL = skill({ id: 'k3', code: 'OLD', name: 'Old skill', active: false })

export const region = (change: Partial<CatalogEntry> = {}): CatalogEntry => ({
  id: 'g1',
  code: 'NORTH',
  name: 'North district',
  active: true,
  version: 1,
  ...change,
})

export const assetType = (change: Partial<CatalogEntry> = {}): CatalogEntry => ({
  id: 'y1',
  code: 'WATER_PUMP',
  name: 'Water pump',
  active: true,
  version: 4,
  skills: [{ id: 'k1', code: 'PUMPS', name: 'Pumps', requirement: 'required' }],
  ...change,
})

/** Of a contact person who can sign in. */
export const invitation = (change: Partial<Invitation> = {}): Invitation => ({
  id: 'm1',
  user_id: 'p1',
  name: 'Farah Malik',
  email: 'farah@example.test',
  role: 'customer',
  technician_id: null,
  customer_account_id: 'c1',
  customer_name: 'Green Hotel',
  status: 'accepted',
  invitation_id: null,
  sent_at: null,
  expires_at: null,
  problem: null,
  allowed_actions: [],
  ...change,
})

export const listedTechnician = (change: Partial<ListedTechnician> = {}): ListedTechnician => ({
  id: 't1',
  user_id: 'u1',
  employee_ref: 'T-1',
  name: 'Amir Raza',
  email: 'amir@example.test',
  phone: null,
  time_zone: null,
  max_active_jobs: 3,
  status: 'active',
  invitation_status: 'accepted',
  skill_count: 1,
  region_count: 1,
  warnings: [],
  version: 7,
  ...change,
})

export const technician = (change: Partial<Technician> = {}): Technician => ({
  ...listedTechnician(),
  skills: [
    { id: 'k1', code: 'PUMPS', name: 'Pumps', proficiency: 'expert', valid_until: '2027-03-01' },
  ],
  regions: [{ id: 'g1', code: 'NORTH', name: 'North district' }],
  work_hours: [
    { weekday: 1, start_time: '08:00:00', end_time: '12:00:00' },
    { weekday: 1, start_time: '13:00:00', end_time: '17:00:00' },
    { weekday: 2, start_time: '22:00:00', end_time: '00:00:00' },
    { weekday: 3, start_time: '00:00:00', end_time: '06:00:00' },
  ],
  effective_time_zone: 'Asia/Karachi',
  open_work_orders: [],
  can_edit_person: true,
  invitation: invitation({ technician_id: 't1', role: 'technician', customer_account_id: null }),
  ...change,
})

export const customer = (change: Partial<Customer> = {}): Customer => ({
  id: 'c1',
  account_ref: 'C-1',
  name: 'Green Hotel',
  contact_email: null,
  contact_phone: null,
  address: 'Main Street 1',
  status: 'active',
  contact_count: 1,
  asset_count: 1,
  version: 5,
  ...change,
})

export const contact = (change: Partial<Contact> = {}): Contact => ({
  user_id: 'p1',
  name: 'Farah Malik',
  email: 'farah@example.test',
  phone: null,
  status: 'active',
  invitation_status: 'accepted',
  can_change_status: true,
  invitation: invitation(),
  version: 1,
  ...change,
})

export const ownedAsset = (change: Partial<Asset> = {}): Asset => ({
  id: 'e1',
  customer_account_id: 'c1',
  customer_name: 'Green Hotel',
  asset_type_id: 'y1',
  asset_type_name: 'Water pump',
  service_region_id: 'g1',
  service_region_name: 'North district',
  external_ref: 'PUMP-1',
  manufacturer: 'FlowTech',
  model: 'FT-9',
  serial_number: 'S-1',
  site_address: null,
  location: 'Cellar',
  install_date: '2024-03-01',
  notes: null,
  status: 'active',
  version: 6,
  ...change,
})

export const timeOff = (change: Partial<TimeOffEntry> = {}): TimeOffEntry => ({
  id: 'o1',
  starts_at: '2026-12-20T19:00:00Z',
  ends_at: '2026-12-22T19:00:00Z',
  kind: 'leave',
  note: null,
  source: 'technician',
  cancelled_at: null,
  can_cancel: true,
  ...change,
})

export const timeOffPage = (items: TimeOffEntry[], time_zone = 'Asia/Karachi') =>
  Response.json({ time_zone, items, next_cursor: null })

/** Checked, and three of its four rows can be applied. */
export const importJob = (change: Partial<Import> = {}): Import => ({
  id: 'i1',
  type: 'skills',
  status: 'validated',
  file_name: 'skills.csv',
  counts: { total: 4, create: 2, update: 1, unchanged: 0, warning: 0, error: 1, applied: 0 },
  problem: null,
  created_by: 'Sam Lee',
  created_at: '2026-12-01T09:00:00Z',
  expires_at: '2026-12-08T09:00:00Z',
  ended_at: null,
  has_rows: true,
  allowed_actions: ['commit', 'cancel', 'download_errors'],
  version: 4,
  ...change,
})

export const importRow = (change: Partial<ImportRow> = {}): ImportRow => ({
  id: 'w4',
  number: 4,
  key: 'FANS',
  action: 'error',
  applied: false,
  errors: [{ code: 'INVALID_VALUE', column: 'active', message: 'Write yes or no.' }],
  warnings: [],
  ...change,
})

export const setupStatus = (change: Partial<Schemas['SetupStatusOut']> = {}) =>
  Response.json({
    counts: {
      skills: 3,
      regions: 2,
      asset_types: 3,
      technicians: 5,
      customers: 2,
      contacts: 1,
      assets: 4,
    },
    ready_for_assignments: true,
    issues: [],
    ...change,
  } satisfies Schemas['SetupStatusOut'])

/** A little of everything, so that every choice in a form has something. */
export function someSetup() {
  answerGet('/admin/setup/status', () => setupStatus())
  answerGet('/admin/skills', () => page([ELECTRICAL, OLD_SKILL, skill()]))
  answerGet('/admin/regions', () =>
    page([region(), region({ id: 'g2', code: 'SOUTH', name: 'South district' })]),
  )
  answerGet('/admin/asset-types', () => page([assetType()]))
  answerGet('/admin/technicians', () => page([listedTechnician()]))
  answerGet('/admin/technicians/:id/time-off', () => timeOffPage([]))
  answerGet('/admin/customers', () => page([customer()]))
  answerGet('/admin/customers/:id/contacts', () => page([contact()]))
  answerGet('/admin/assets', () => page([ownedAsset()]))
}
