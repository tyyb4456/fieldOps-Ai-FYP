import { describe, expect, it } from 'vitest'
import { changesSomething, toolText } from './words'

const ADMIN_TOOLS = [
  'get_operational_summary',
  'list_pending_approvals',
  'get_complaint_statistics',
  'list_complaints',
  'list_unassigned_complaints',
  'list_overdue_complaints',
  'list_blocked_complaints',
  'list_active_work_orders',
  'list_technicians',
  'get_technician_availability',
  'get_complaint_details',
  'get_investigation_results',
  'get_technician_recommendations',
]

describe('the steps of the admin assistant', () => {
  it('has words for every tool, and none of them changes something', () => {
    for (const name of ADMIN_TOOLS) {
      expect(toolText({ name, status: 'succeeded' })).toMatch(/^Looked up /)
      expect(changesSomething(name)).toBe(false)
    }
  })

  it('still marks the tools that prepare a card', () => {
    expect(changesSomething('cancel_complaint')).toBe(true)
    expect(toolText({ name: 'list_blocked_complaints', status: 'running' })).toBe(
      'Looking up blocked complaints…',
    )
  })
})
