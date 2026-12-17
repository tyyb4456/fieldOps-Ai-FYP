import { expect, type APIRequestContext } from '@playwright/test'
import type { components, paths } from '../src/lib/api/schema'

/**
 * What other people do in the meantime, through the same API. So a test follows one person on
 * the screen. Every test makes its own complaint and ends it: a technician can only have a few
 * open jobs, and all tests share one database.
 */

type Schemas = components['schemas']
type Complaint = Schemas['ComplaintDetailsOut']
type Reviews = paths['/api/v1/reviews/pending']['get']['parameters']['query']

const CUSTOMER = 'Farah Malik'
const ADMIN = 'Demo Admin'
const TECHNICIAN = 'Amir Raza'

interface NewComplaint {
  asset?: 'DEMO-AC-1' | 'DEMO-PUMP-1'
  severity?: Schemas['Severity']
}

export class Others {
  private tokens = new Map<string, string>()
  private keys = 0

  private request: APIRequestContext

  constructor(request: APIRequestContext) {
    this.request = request
  }

  private async token(name: string) {
    const known = this.tokens.get(name)
    if (known) return known
    const people = (await (await this.request.get('/local-sign-in/people')).json()) as {
      id: string
      name: string
    }[]
    const id = people.find((person) => person.name === name)?.id
    const answer = await this.request.post('/local-sign-in/token', { data: { person_id: id } })
    const { token } = (await answer.json()) as { token: string }
    this.tokens.set(name, token)
    return token
  }

  private async call<T>(name: string, path: string, data?: object): Promise<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${await this.token(name)}` }
    if (data) headers['Idempotency-Key'] = `e2e-${Date.now()}-${this.keys++}`
    const answer = data
      ? await this.request.post(`/api/v1${path}`, { headers, data })
      : await this.request.get(`/api/v1${path}`, { headers })
    expect(answer.ok(), `${name} ${path}: ${await answer.text()}`).toBe(true)
    return (await answer.json()) as T
  }

  complaint(id: string) {
    return this.call<Complaint>(ADMIN, `/complaints/${id}`)
  }

  /** The workflow takes its steps in the background. */
  async waitFor(id: string, status: Schemas['ComplaintStatus']) {
    await expect.poll(async () => (await this.complaint(id)).status).toBe(status)
  }

  /** The workflow asks in the background too. */
  async waitForQuestion(id: string) {
    await expect
      .poll(async () => (await this.complaint(id)).information_requests.length)
      .toBeGreaterThan(0)
  }

  /** A complaint about equipment of the hotel. */
  async report(description: string, { asset = 'DEMO-AC-1', ...more }: NewComplaint = {}) {
    const assets = await this.call<Schemas['OwnAssetPage']>(CUSTOMER, `/me/assets?q=${asset}`)
    return this.call<Schemas['ComplaintCreated']>(CUSTOMER, '/complaints', {
      ...more,
      description,
      asset_id: assets.items[0]!.id,
      confirm_not_duplicate: true,
    })
  }

  /** The references of everything that the app finds similar to a new problem with it. */
  async similar(asset: NonNullable<NewComplaint['asset']>) {
    const assets = await this.call<Schemas['OwnAssetPage']>(CUSTOMER, `/me/assets?q=${asset}`)
    const path = `/complaints/similar?asset_id=${assets.items[0]!.id}`
    const { items } = await this.call<Schemas['SimilarComplaints']>(CUSTOMER, path)
    return items.map(({ display_reference }) => display_reference)
  }

  private async review(id: string, type: NonNullable<NonNullable<Reviews>['type']>) {
    let found: Schemas['PendingReviewItem'] | undefined
    await expect
      .poll(async () => {
        const path = `/reviews/pending?limit=100&type=${type}`
        const { items } = await this.call<Schemas['PendingReviewPage']>(ADMIN, path)
        found = items.find(({ complaint_id }) => complaint_id === id)
        return found !== undefined
      })
      .toBe(true)
    return found!
  }

  async decide(
    id: string,
    type: 'complaint' | 'report' | 'cancellation_request',
    decision: Schemas['Decision'],
    comment?: string,
  ) {
    const { review_id, version } = await this.review(id, type)
    await this.call(ADMIN, `/reviews/${review_id}/decision`, {
      decision,
      comment,
      expected_version: version,
    })
  }

  async assign(id: string, name = TECHNICIAN) {
    const { review_id, version } = await this.review(id, 'assignment')
    const review = await this.call<Schemas['ReviewDetailsOut']>(ADMIN, `/reviews/${review_id}`)
    const technician = review.technicians?.eligible.find((one) => one.name === name)
    expect(technician, `${name} can take the job`).toBeDefined()
    await this.call(ADMIN, `/reviews/${review_id}/assignment-decision`, {
      decision: 'approve',
      technician_id: technician!.technician_id,
      expected_version: version,
    })
  }

  private async job(id: string) {
    const { work_orders } = await this.complaint(id)
    const path = `/work-orders/${work_orders.at(-1)!.work_order_id}`
    const { assignment } = await this.call<Schemas['WorkOrderOut']>(ADMIN, path)
    // Whoever has the job now.
    const name = assignment!.technician_name
    return { path, name, order: await this.call<Schemas['WorkOrderOut']>(name, path) }
  }

  async start(id: string) {
    const { path, name, order } = await this.job(id)
    await this.call(name, `${path}/start`, { expected_version: order.version })
  }

  /** From the approval until the technician works on it. */
  async startWork(id: string) {
    await this.decide(id, 'complaint', 'approve')
    await this.assign(id)
    await this.start(id)
  }

  /** Without an outcome, it is incomplete, and the technician is asked for it. */
  async sendReport(id: string, outcome: Schemas['CompletionOutcome'] | null = 'fixed') {
    const { path, name, order } = await this.job(id)
    await this.call(name, `${path}/completion`, {
      work_performed: ['Cleaned the drain line.'],
      observations: ['The water runs off again.'],
      outcome,
      outcome_explanation: outcome === 'not_fixed' ? 'A new pump is needed.' : null,
      expected_version: order.version,
    })
  }

  /** From the report of the technician until the customer is asked. */
  async finishWork(id: string) {
    await this.sendReport(id)
    await this.decide(id, 'report', 'approve')
    await this.waitFor(id, 'awaiting_customer_confirmation')
  }

  /** The customer wants to stop, after the work has started. */
  async askToCancel(id: string, reason_text: string) {
    const { version } = await this.complaint(id)
    const body = { reason_text, expected_version: version }
    await this.call(CUSTOMER, `/complaints/${id}/cancel`, body)
  }

  /** The customer says that it is fixed. */
  async confirm(id: string) {
    const { version } = await this.complaint(id)
    const body = { outcome: 'fixed', expected_version: version }
    await this.call(CUSTOMER, `/complaints/${id}/resolution`, body)
  }

  /** Ends what a test has made. */
  async cancel(id: string) {
    const { version } = await this.complaint(id)
    await this.call(ADMIN, `/admin/complaints/${id}/cancel`, {
      reason_code: 'admin_decision',
      reason_text: 'This was only a test.',
      expected_version: version,
    })
  }
}
