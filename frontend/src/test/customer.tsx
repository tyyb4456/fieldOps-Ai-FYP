import { render, screen } from '@testing-library/react'
import { App } from '@/app/App'
import type { Complaint, ListedComplaint } from '@/features/complaints/queries'
import type { OwnAsset, Similar } from '@/features/customer/queries'
import type { SavedFile } from '@/features/files/queries'
import type { Me, Role } from '@/features/identity/use-me'
import type { Question } from '@/features/questions/use-answer'
import type { Schemas } from '@/lib/api/client'
import './areas'
import { setSession } from './clerk'
import { answerGet, page } from './server'

/** Made-up records as the API sends them. */

export const ID = 'c0000000-0000-4000-8000-000000000001'
export const OLD_ID = 'c0000000-0000-4000-8000-000000000002'
const AT = '2026-12-01T09:00:00Z'

const item = {
  complaint_id: ID,
  display_reference: 'FO-7',
  status: 'pending_admin_review' as const,
  description: 'Water is leaking.',
  content_deleted_at: null,
  severity: 'not_working' as const,
  priority: null,
  asset_id: 'asset-1',
  version: 3,
  created_at: AT,
  updated_at: AT,
  account_name: 'Green Hotel',
}

export const listed = (change: Partial<ListedComplaint> = {}): ListedComplaint => ({
  ...item,
  asset_type: 'Water pump',
  asset_reference: 'PUMP-1',
  ...change,
})

export const complaint = (change: Partial<Complaint> = {}): Complaint => ({
  ...item,
  summary: null,
  symptoms: {},
  reported_by: 'Sam Lee',
  asset: {
    id: 'asset-1',
    reference: 'PUMP-1',
    type_name: 'Water pump',
    manufacturer: 'FlowTech',
    model: 'FT-9',
    serial_number: null,
    site_address: null,
    location: 'Cellar',
  },
  completed_at: null,
  closed_by: null,
  confirmation_due_at: null,
  reopen_count: 0,
  cancelled_at: null,
  cancel_reason_code: null,
  cancel_reason_text: null,
  related: { follow_up_of: null, duplicate_of: null, follow_ups: [] },
  work_orders: [],
  notes: [],
  allowed_actions: ['add_note', 'cancel'],
  reopen_deadline: null,
  information_requests: [],
  cancellation_request: null,
  pending_reviews: [],
  ...change,
})

export const question = (change: Partial<Question> = {}): Question => ({
  id: 'q1',
  complaint_id: ID,
  complaint_reference: 'FO-7',
  work_order_id: null,
  kind: 'complaint_clarification',
  prompt: 'Which floor is it on?',
  fields: [
    {
      key: 'details',
      label: 'Your answer',
      type: 'string',
      required: true,
      hint: null,
      options: [],
    },
  ],
  status: 'open',
  due_at: null,
  created_at: AT,
  allowed_actions: ['answer'],
  ...change,
})

export const asset = (change: Partial<OwnAsset> = {}): OwnAsset => ({
  ...complaint().asset!,
  customer_account_id: 'a1',
  account_name: 'Green Hotel',
  ...change,
})

export const similar = (change: Partial<Similar> = {}): Similar => ({
  complaint_id: OLD_ID,
  display_reference: 'FO-2',
  status: 'in_progress',
  created_at: AT,
  description: 'The pump is loud.',
  match_reason: 'open_same_asset',
  allowed_actions: ['add_note'],
  ...change,
})

export const entry = (change: Partial<Schemas['TimelineItem']> = {}): Schemas['TimelineItem'] => ({
  id: 't1',
  at: AT,
  previous_status: null,
  status: 'pending_admin_review',
  reason: null,
  by: 'customer',
  actor_name: 'Sam Lee',
  ...change,
})

interface Person {
  userId?: string
  roles?: Role[]
  accounts?: Me['customer_accounts']
  permissions?: Me['permissions']
  /** True: somebody answers in the chat. */
  chat?: boolean
}

/** Opens the real app as this person. Lists are empty until a test says otherwise. */
export function openAs(
  path: string,
  {
    userId = 'user_1',
    roles = ['customer'],
    accounts = [{ id: 'a1', name: 'Green Hotel' }],
    permissions = [],
    chat = false,
  }: Person = {},
) {
  setSession({ userId })
  const me: Me = {
    user: { id: userId, display_name: 'Sam Lee', email: 'sam@example.test', emails_enabled: true },
    organizations: [{ id: 'org', name: 'Acme Service', roles }],
    active_organization_id: 'org',
    roles,
    permissions,
    customer_accounts: accounts,
    technician_profile_id: null,
    chat_areas: chat ? roles : [],
  }
  answerGet('/me', () => Response.json(me))
  window.history.replaceState(null, '', path)
  return render(<App publishableKey="pk_test_made_up" />)
}

export function emptyLists() {
  const paths = ['/complaints', '/information-requests', '/me/assets', '/complaints/:id/timeline']
  for (const path of paths) answerGet(path, () => page([]))
  answerGet('/complaints/similar', () => Response.json({ items: [] }))
  noFiles()
}

/** No photos, files or finished jobs on any complaint. */
export function noFiles() {
  answerGet('/complaints/:id/files', () => Response.json({ items: [] }))
  answerGet('/complaints/:id/reports', () => Response.json({ items: [] }))
}

export const completionReport = (
  change: Partial<Schemas['CompletionReportOut']> = {},
): Schemas['CompletionReportOut'] => ({
  report_id: 'cr-1',
  complaint_reference: 'FO-7',
  equipment: complaint().asset,
  finished_at: AT,
  outcome: 'fixed',
  work_performed: ['Changed the seal.'],
  parts_used: ['Seal 12 mm'],
  observations: [],
  files: [],
  ...change,
})

export const savedFile = (change: Partial<SavedFile> = {}): SavedFile => ({
  id: 'f0000000-0000-4000-8000-000000000001',
  type: 'photo',
  content_type: 'image/jpeg',
  size_bytes: 120_000,
  file_name: 'leak.jpg',
  description: null,
  by: 'customer',
  used_for: 'complaint',
  used_by_id: null,
  work_order_id: null,
  state: 'available',
  refusal: null,
  has_preview: true,
  created_at: AT,
  ...change,
})

export const heading = (name: string | RegExp) => screen.findByRole('heading', { level: 1, name })
