import type { Question } from '@/features/questions/use-answer'
import type { Job } from '@/features/technician/queries'
import type { WorkOrder } from '@/features/work-orders/queries'
import { JOB_ID, workOrder } from './admin'
import { noFiles, openAs, question } from './customer'
import { answerGet, page } from './server'

/** Made-up records as a technician gets them. */

export const openAsTechnician = (path: string) =>
  openAs(path, { roles: ['technician'], accounts: [], permissions: ['availability:update_own'] })

/** A technician does not learn who had the job before. */
export const job = (change: Partial<WorkOrder> = {}): WorkOrder =>
  workOrder({
    assignment_history: [],
    allowed_actions: ['add_update', 'submit_completion'],
    ...change,
  })

export const listedJob = (change: Partial<WorkOrder> = {}): Job => job(change)

export const correction = (change: Partial<Question> = {}): Question =>
  question({
    id: 'q-report',
    kind: 'report_correction',
    work_order_id: JOB_ID,
    prompt: 'Which seal did you use?',
    ...change,
  })

export const missingDetails = (change: Partial<Question> = {}): Question =>
  question({
    id: 'q-missing',
    kind: 'completion_details',
    work_order_id: JOB_ID,
    prompt: 'Your report is not complete yet. Please add what is missing.',
    fields: [
      {
        key: 'outcome',
        label: 'Is the problem fixed?',
        type: 'choice',
        required: true,
        hint: null,
        options: ['fixed', 'not_fixed'],
      },
      {
        key: 'outcome_explanation',
        label: 'Why is it not fixed?',
        type: 'string',
        required: false,
        hint: 'Needed when the problem is not fixed.',
        options: [],
      },
    ],
    ...change,
  })

export function emptyTechnician() {
  for (const path of ['/information-requests', '/work-orders/assigned']) {
    answerGet(path, () => page([]))
  }
  noFiles()
}
