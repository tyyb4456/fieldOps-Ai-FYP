import { describe, expect, it } from 'vitest'
import {
  changesSomething,
  DECISION_BUTTON,
  DECISION_WILL,
  decisionKey,
  STEP_BUTTON,
  toolText,
} from './words'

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
  'list_customer_equipment',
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

describe('the steps that only look something up', () => {
  it.each([
    ['get_my_work_orders', 'Looked up your jobs'],
    ['get_my_schedule', 'Looked up your schedule'],
    ['get_work_order_details', 'Looked up the job'],
    ['get_open_information_requests', 'Looked up our questions to you'],
    ['search_technical_knowledge', 'Looked for technical knowledge'],
    ['search_customer_knowledge', 'Looked in the manuals'],
  ])('has words for %s, which changes nothing', (name, text) => {
    expect(toolText({ name, status: 'succeeded' })).toBe(text)
    expect(changesSomething(name)).toBe(false)
  })
})

describe('what the technician assistant writes down', () => {
  it.each([
    ['record_technician_observation', 'Wrote it down'],
    ['record_parts_used', 'Wrote down the parts'],
  ])('says so for %s', (name, text) => {
    expect(toolText({ name, status: 'succeeded' })).toBe(text)
    expect(changesSomething(name)).toBe(true)
  })
})

describe('what the technician assistant prepares', () => {
  it.each([
    ['report_blocker', 'Prepared a card to say that you cannot go on'],
    ['attach_evidence', 'Prepared a card for photos and files'],
    ['submit_requested_information', 'Prepared a card to send your answer'],
    ['submit_completion_details', 'Prepared a card to send the report'],
  ])('says so for %s', (name, text) => {
    expect(toolText({ name, status: 'succeeded' })).toBe(text)
    expect(changesSomething(name)).toBe(true)
  })
})

describe('the decisions of an admin', () => {
  it('prepares a card and says so', () => {
    expect(changesSomething('record_review_decision')).toBe(true)
    expect(toolText({ name: 'record_review_decision', status: 'succeeded' })).toBe(
      'Prepared a card for your decision',
    )
  })

  it.each([
    ['record_assignment_decision', 'Prepared a card for your choice of a technician'],
    ['release_technician', 'Prepared a card to release the technician'],
    ['change_complaint', 'Prepared a card to change the complaint'],
  ])('says the same for %s', (name, text) => {
    expect(changesSomething(name)).toBe(true)
    expect(toolText({ name, status: 'succeeded' })).toBe(text)
  })

  it('names the buttons of a release and a change', () => {
    expect(STEP_BUTTON).toEqual({ released: 'Release technician', changed: 'Save the change' })
  })

  it('names a reopen review apart from a new complaint', () => {
    const review = { id: 'r', type: 'complaint_review', decision: 'rejected' } as const
    expect(decisionKey({ ...review, kind: 'reopen' })).toBe('reopen:rejected')
    expect(decisionKey({ ...review, kind: 'initial' })).toBe('complaint_review:rejected')
    expect(DECISION_BUTTON['reopen:rejected']).toBe('Reject reopening')
  })

  it('has a button and words for every decision that a card can make', () => {
    expect(Object.keys(DECISION_BUTTON).sort()).toEqual(Object.keys(DECISION_WILL).sort())
    expect(Object.keys(DECISION_BUTTON)).toHaveLength(12)
  })
})
