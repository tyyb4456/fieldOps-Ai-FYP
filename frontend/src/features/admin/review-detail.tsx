import { useState } from 'react'
import { Link } from 'react-router'
import { Attention } from '@/components/attention'
import { DateTime } from '@/components/date-time'
import { Facts } from '@/components/facts'
import { Section } from '@/components/section'
import { LoadingState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Journey } from '@/features/complaints/journey'
import { Notes, Problem } from '@/features/complaints/problem'
import { staffFacts } from '@/features/complaints/staff-facts'
import { symptomName, symptomValue } from '@/features/complaints/words'
import { FilesSection } from '@/features/files/saved-files'
import { Investigation } from '@/features/work-orders/investigation'
import { useWorkOrder } from '@/features/work-orders/queries'
import { Report, RequiredSkills, WorkUpdates } from '@/features/work-orders/report'
import type { Schemas } from '@/lib/api/client'
import { Assignment } from './assignment'
import { CustomerReport } from './customer-report'
import { ChooseDialog, DecisionDialog } from './decision-dialog'
import { wordsFor } from './decisions'
import { NextStep } from './next-step'
import { complaintPath, reviewPath } from './paths'
import { useFollowedComplaint, type Review } from './queries'
import { NO_CHOICES } from './report-choices'
import { DECIDED } from './words'
import { EditSkillsButton, ReleaseButton } from './work-order'

type Open = Schemas['Decision'] | Schemas['TechnicianAssessment'] | null

interface ReviewDetailProps {
  review: Review
  onCheckAgain: () => void
  isChecking: boolean
}

export function ReviewDetail({ review, onCheckAgain, isChecking }: ReviewDetailProps) {
  // Not derived from what is allowed: a dialog stays open when somebody else was faster.
  const [open, setOpen] = useState<Open>(null)
  const [choices, setChoices] = useState(NO_CHOICES)
  const close = () => setOpen(null)
  const { complaint, type, technicians, report, work_order_id, investigation } = review
  const isPending = review.status === 'pending'
  const canAccept = type === 'report_review' && report && review.allowed_actions.includes('approve')

  return (
    <div className="grid items-start gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
      <div className="flex min-w-0 flex-col gap-8">
        <Journey complaint={complaint} />
        {type === 'cancellation_request' && (
          <Quote title="Why the customer wants to cancel" text={review.reason} />
        )}
        {review.kind === 'reopen' && (
          <Quote title="Why the customer opened it again" text={review.reason} />
        )}
        {type === 'report_review' && report && (
          <Section title="The report">
            <Report report={report} />
          </Section>
        )}
        {canAccept && (
          <CustomerReport
            report={report}
            files={review.shareable_files}
            choices={choices}
            onChange={setChoices}
          />
        )}
        {review.work_updates.length > 0 && (
          <Section title="During the work">
            <WorkUpdates updates={review.work_updates} />
          </Section>
        )}
        {investigation && <Investigation report={investigation} />}
        {technicians && (
          <>
            {work_order_id && <SkillsNeeded workOrderId={work_order_id} />}
            <Assignment
              technicians={technicians}
              canChoose={review.allowed_actions.includes('approve')}
              onChoose={setOpen}
              onCheckAgain={onCheckAgain}
              isChecking={isChecking}
            />
          </>
        )}
        <Problem complaint={complaint} more={staffFacts(complaint)} />
        <Answers answers={review.customer_answers} />
        <Notes notes={complaint.notes} />
        <FilesSection complaintId={complaint.complaint_id} />
        {review.earlier_work.map((earlier) => (
          <Section key={earlier.work_order_id} title={`Earlier work ${earlier.display_reference}`}>
            {earlier.report ? <Report report={earlier.report} /> : <p>There is no report.</p>}
          </Section>
        ))}
      </div>

      <div className="flex min-w-0 flex-col gap-6 lg:sticky lg:top-8">
        {isPending ? <Decide review={review} onDecide={setOpen} /> : <Decided review={review} />}
        <p>
          <Link className="font-medium underline" to={complaintPath(complaint.complaint_id)}>
            Everything about {complaint.display_reference}
          </Link>
        </p>
      </div>

      {typeof open === 'string' && (
        <DecisionDialog review={review} decision={open} choices={choices} onClose={close} />
      )}
      {typeof open === 'object' && open && (
        <ChooseDialog review={review} technician={open} onClose={close} />
      )}
    </div>
  )
}

const Quote = ({ title, text }: { title: string; text: string | null }) => (
  <Section title={title}>
    <p className="wrap-anywhere whitespace-pre-wrap">{text ?? 'No reason was given.'}</p>
  </Section>
)

function Answers({ answers }: { answers: Schemas['CustomerAnswer'][] }) {
  if (answers.length === 0) return null
  return (
    <Section title="What the customer answered">
      <ul className="flex flex-col gap-3">
        {answers.map((answer) => (
          <li key={answer.answered_at} className="rounded-lg bg-muted p-4">
            <p className="font-medium wrap-anywhere whitespace-pre-wrap">{answer.question}</p>
            {Object.entries(answer.answers).map(([name, value], _, all) => (
              <p key={name} className="wrap-anywhere whitespace-pre-wrap">
                {all.length > 1 && `${symptomName(name)}: `}
                {symptomValue(value)}
              </p>
            ))}
            <p className="mt-1 text-sm text-muted-foreground">
              {answer.answered_by} · <DateTime at={answer.answered_at} />
            </p>
          </li>
        ))}
      </ul>
    </Section>
  )
}

function SkillsNeeded({ workOrderId }: { workOrderId: string }) {
  const query = useWorkOrder(workOrderId)
  return (
    <Section
      title="What the job needs"
      action={query.data && <EditSkillsButton workOrder={query.data} />}
    >
      <QueryState query={query}>
        {({ required_skills }) => (
          <Facts
            facts={[{ label: 'Skills', value: <RequiredSkills skills={required_skills} /> }]}
          />
        )}
      </QueryState>
    </Section>
  )
}

const VARIANTS = { approve: 'default', request_changes: 'outline', reject: 'outline' } as const

interface DecideProps {
  review: Review
  onDecide: (decision: Schemas['Decision']) => void
}

function Decide({ review, onDecide }: DecideProps) {
  const { type, allowed_actions, report, work_order_id, attempt, manual_selection } = review
  // A technician is chosen in the list, beside the person.
  const decisions = allowed_actions.filter(
    (decision) => !(type === 'assignment_review' && decision === 'approve'),
  )
  const isNotFixed = type === 'report_review' && report?.outcome === 'not_fixed'
  return (
    <Attention title="Your decision">
      {manual_selection ? (
        <p>
          The suggestions were turned down {attempt ? attempt.of : 3} times. Choose a technician
          yourself: this job cannot be turned down again.
        </p>
      ) : (
        attempt && (
          <p className="text-sm">
            Attempt {attempt.number} of {attempt.of}
          </p>
        )
      )}
      {type === 'assignment_review' && allowed_actions.includes('approve') && (
        <p>Choose a technician from the list.</p>
      )}
      {isNotFixed && (
        <p>
          The technician says that it is not fixed, so this cannot be accepted. Send the report
          back, or give the job to somebody else.
        </p>
      )}
      <div className="flex w-full flex-col gap-2">
        {decisions.map((decision) => (
          <Button key={decision} variant={VARIANTS[decision]} onClick={() => onDecide(decision)}>
            {wordsFor(review, decision).button}
          </Button>
        ))}
        {isNotFixed && work_order_id && <Release workOrderId={work_order_id} />}
      </div>
      {allowed_actions.length === 0 && <NotNow review={review} />}
    </Attention>
  )
}

function Release({ workOrderId }: { workOrderId: string }) {
  const { data } = useWorkOrder(workOrderId)
  return data ? <ReleaseButton workOrder={data} /> : null
}

/** A request to cancel waits while a report has to be checked. */
function NotNow({ review }: { review: Review }) {
  const { data } = useFollowedComplaint(review.complaint.complaint_id)
  const other = data?.pending_reviews.find(({ review_id }) => review_id !== review.review_id)
  return (
    <>
      <p>This cannot be decided at the moment.</p>
      {other?.type === 'report_review' && (
        <p>
          There is a report to check first:{' '}
          <Link className="font-medium underline" to={reviewPath(other.review_id)}>
            Check the report
          </Link>
        </p>
      )}
    </>
  )
}

function Decided({ review }: { review: Review }) {
  const { decision, closed_reason } = review
  const query = useFollowedComplaint(review.complaint.complaint_id)
  return (
    <>
      <Section title="Already decided">
        {decision ? (
          <>
            <p className="font-medium">{DECIDED[decision.decision]}</p>
            <p className="text-sm text-muted-foreground">
              {decision.decided_by} · <DateTime at={decision.recorded_at} />
            </p>
            {decision.comment && (
              <p className="mt-2 wrap-anywhere whitespace-pre-wrap">{decision.comment}</p>
            )}
          </>
        ) : (
          <p>{closed_reason ?? 'It was closed without a decision.'}</p>
        )}
      </Section>
      <QueryState query={query} loading={<LoadingState rows={1} />}>
        {(complaint) => <NextStep complaint={complaint} />}
      </QueryState>
    </>
  )
}
