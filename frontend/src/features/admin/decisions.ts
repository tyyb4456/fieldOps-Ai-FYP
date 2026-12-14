/** What each answer to a review means, in the words of the buttons and dialogs. */

import type { TextDialogWords } from '@/components/forms/text-dialog'
import type { Schemas } from '@/lib/api/client'
import type { Review } from './queries'

type Decision = Schemas['Decision']

export interface DecisionWords extends TextDialogWords {
  button: string
  /** After it was saved. */
  done: string
}

const ONLY_STAFF = 'Only for your team. The customer does not see it.'
const CUSTOMER_READS = 'The customer can read this.'
const BACKGROUND = 'The next step runs in the background.'

export function wordsFor(review: Review, decision: Decision): DecisionWords {
  const reference = review.complaint.display_reference
  const note = { label: 'Note', hint: ONLY_STAFF }
  switch (review.type) {
    case 'complaint_review': {
      const again = review.kind === 'reopen'
      if (decision === 'approve') {
        return {
          ...note,
          button: again ? 'Work on it again' : 'Approve',
          title: again ? `Work on ${reference} again?` : `Approve ${reference}?`,
          description: 'A work order is made, and then you choose a technician.',
          submitLabel: again ? 'Work on it again' : 'Approve',
          done: `Approved. ${BACKGROUND}`,
        }
      }
      if (decision === 'reject') {
        return {
          button: again ? 'Leave it finished' : 'Reject',
          title: again ? `Leave ${reference} finished?` : `Reject ${reference}?`,
          description: again
            ? 'The earlier result stays, and nobody goes there again.'
            : 'Nobody works on it, and the complaint ends here.',
          label: 'Why?',
          hint: CUSTOMER_READS,
          missing: 'Tell the customer why.',
          submitLabel: again ? 'Leave it finished' : 'Reject',
          destructive: true,
          done: again ? `${reference} stays finished.` : `${reference} is rejected.`,
        }
      }
      return {
        button: 'Ask the customer',
        title: 'Ask the customer',
        description: 'The complaint comes back here when the answer is there.',
        label: 'Your question',
        hint: 'The customer gets it exactly like this.',
        missing: 'Write your question.',
        submitLabel: 'Send question',
        done: 'The customer was asked.',
      }
    }
    case 'assignment_review': {
      // Choosing somebody starts at that person.
      const label = review.technicians?.eligible.length ? 'None of these' : 'Make a new list'
      return {
        button: label,
        title: `${label}?`,
        description:
          'A new list is made in the background. The same people can be on it again, if nothing has changed until then.',
        label: 'Why?',
        hint: 'Only for your team. Customers and technicians do not see it.',
        missing: 'Say why you need another list.',
        submitLabel: label,
        done: `Saved. ${BACKGROUND}`,
      }
    }
    case 'report_review':
      if (decision === 'approve') {
        return {
          ...note,
          button: 'Accept the report',
          title: 'Accept the report?',
          description: 'The job is finished, and the customer is asked whether it is fixed.',
          submitLabel: 'Accept the report',
          done: `Accepted. ${BACKGROUND}`,
        }
      }
      return {
        button: 'Send it back',
        title: 'Send the report back?',
        description: 'The same technician goes on and sends a new report.',
        label: 'What is missing or wrong?',
        hint: 'The technician gets it as a question. The customer does not see it.',
        missing: 'Tell the technician what to change.',
        submitLabel: 'Send it back',
        done: 'The technician was asked to change the report.',
      }
    case 'cancellation_request':
      if (decision === 'approve') {
        return {
          button: 'Cancel the complaint',
          title: `Cancel ${reference}?`,
          description: 'The work stops, and the technician loses the job.',
          label: 'Message to the customer',
          hint: CUSTOMER_READS,
          submitLabel: 'Cancel the complaint',
          destructive: true,
          done: `${reference} is cancelled.`,
        }
      }
      return {
        button: 'Go on with the work',
        title: 'Go on with the work?',
        description: 'The complaint is not cancelled. The customer can ask again.',
        label: 'Why?',
        hint: CUSTOMER_READS,
        missing: 'Tell the customer why the work goes on.',
        submitLabel: 'Go on with the work',
        done: 'The work goes on, and the customer can read why.',
      }
  }
}
