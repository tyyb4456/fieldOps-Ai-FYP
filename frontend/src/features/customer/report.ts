import { z } from 'zod'
import { requiredText } from '@/components/forms/use-action-form'
import type { Complaint } from '@/features/complaints/queries'
import type { Schemas } from '@/lib/api/client'

/** The answer "My equipment is not on the list". */
export const NOT_LISTED = 'not_listed'

const MAX_DESCRIPTION = 4000
const MAX_SYMPTOM = 500

/** The form as the person fills it in. */
export interface Report {
  asset_id: string
  customer_account_id: string
  description: string
  severity: Schemas['Severity'] | ''
  error_code: string
  confirm_not_duplicate: boolean
}

/** A follow-up starts with the same equipment. */
export const emptyReport = (followUpOf: Complaint | null): Report => ({
  asset_id: followUpOf ? (followUpOf.asset?.id ?? NOT_LISTED) : '',
  customer_account_id: '',
  description: '',
  severity: '',
  error_code: '',
  confirm_not_duplicate: false,
})

export const reportSchema = (accounts: number): z.ZodType<Report, Report> =>
  z
    .object({
      asset_id: z.string().min(1, 'Choose the equipment, or say that it is not on the list.'),
      customer_account_id: z.string(),
      description: requiredText(MAX_DESCRIPTION, 'Describe what is wrong.'),
      severity: z.enum(['', 'safety_risk', 'not_working', 'partly_working', 'minor']),
      error_code: z
        .string()
        .max(MAX_SYMPTOM, `This is too long. Use at most ${MAX_SYMPTOM} characters.`),
      confirm_not_duplicate: z.boolean(),
    })
    .superRefine(({ asset_id, customer_account_id }, context) => {
      if (asset_id === NOT_LISTED && accounts > 1 && !customer_account_id) {
        context.addIssue({
          code: 'custom',
          path: ['customer_account_id'],
          message: 'Choose who this is for.',
        })
      }
    })

export function toComplaint(report: Report, followUpOf: string | null): Schemas['ComplaintCreate'] {
  const listed = report.asset_id !== NOT_LISTED
  const code = report.error_code.trim()
  return {
    description: report.description,
    asset_id: listed ? report.asset_id : null,
    // With equipment, the account is the one that it belongs to.
    customer_account_id: (!listed && report.customer_account_id) || null,
    symptoms: code ? { error_code: code } : {},
    severity: report.severity || null,
    confirm_not_duplicate: report.confirm_not_duplicate,
    follow_up_of_complaint_id: followUpOf,
  }
}
