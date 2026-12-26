import { toast } from 'sonner'
import { TextDialog } from '@/components/forms/text-dialog'
import type { Schemas } from '@/lib/api/client'
import { wordsFor } from './decisions'
import { useDecide, useDecideAssignment, type Review } from './queries'
import { summaryOf, type ReportChoices } from './report-choices'
import { whyNot } from './words'

interface DecisionDialogProps {
  /** The latest state, also after a conflict: its version is sent. */
  review: Review
  onClose: () => void
}

/** Every answer except the choice of a technician. */
export function DecisionDialog({
  review,
  decision,
  choices,
  onClose,
}: DecisionDialogProps & { decision: Schemas['Decision']; choices: ReportChoices }) {
  const words = wordsFor(review, decision)
  const common = {
    words,
    allowed: review.allowed_actions.includes(decision),
    onDone: () => void toast.success(words.done),
    onClose,
  }
  const decide = useDecide(review.review_id)
  const decideAssignment = useDecideAssignment(review.review_id)
  if (review.type === 'assignment_review') {
    return (
      <TextDialog
        {...common}
        action={decideAssignment}
        input={(comment) => ({
          decision: 'reject' as const,
          comment,
          expected_version: review.version,
        })}
      />
    )
  }
  const accepted = review.type === 'report_review' && decision === 'approve' ? review.report : null
  return (
    <TextDialog
      {...common}
      action={decide}
      input={(text) => ({
        decision,
        comment: text || null,
        expected_version: review.version,
        ...(accepted && { customer_report: choices }),
      })}
    >
      {accepted && (
        <p>The customer will read: {summaryOf(accepted, choices)}. This cannot be changed later.</p>
      )}
    </TextDialog>
  )
}

interface ChooseDialogProps extends DecisionDialogProps {
  technician: Schemas['TechnicianAssessment']
}

export function ChooseDialog({ review, technician, onClose }: ChooseDialogProps) {
  const { technician_id: id, name } = technician
  const reference = review.complaint.display_reference
  // The rules run again when it is saved. Somebody can have become unavailable since then.
  const refused = review.technicians?.not_eligible.find(({ technician_id }) => technician_id === id)
  return (
    <TextDialog
      words={{
        title: `Give ${reference} to ${name}?`,
        description: `${name} sees the job at once and can start.`,
        label: 'Note',
        hint: 'Only for your team. Customers and technicians do not see it.',
        submitLabel: `Choose ${name}`,
      }}
      allowed={
        review.allowed_actions.includes('approve') &&
        !!review.technicians?.eligible.some(({ technician_id }) => technician_id === id)
      }
      action={useDecideAssignment(review.review_id)}
      input={(comment) => ({
        decision: 'approve' as const,
        technician_id: id,
        comment: comment || null,
        expected_version: review.version,
      })}
      onDone={() => void toast.success(`${name} has the job.`)}
      onClose={onClose}
    >
      {refused && <p className="font-medium">{[name, ...whyNot(refused)].join(' · ')}</p>}
    </TextDialog>
  )
}
