import { useState } from 'react'
import { Link } from 'react-router'
import { DateTime } from '@/components/date-time'
import { Section } from '@/components/section'
import { Button } from '@/components/ui/button'
import { History } from '@/features/complaints/history'
import { Journey } from '@/features/complaints/journey'
import { Notes, Problem } from '@/features/complaints/problem'
import type { Complaint } from '@/features/complaints/queries'
import { Related } from '@/features/complaints/related'
import { staffFacts } from '@/features/complaints/staff-facts'
import { OpenChatButton } from '@/features/conversations/open-chat-button'
import { FilesSection } from '@/features/files/saved-files'
import type { Question } from '@/features/questions/use-answer'
import { CompletionReports } from '@/features/reports/completion-report'
import type { Schemas } from '@/lib/api/client'
import { CancelDialog, DuplicateDialog, UpdateDialog, WithdrawDialog } from './dialogs'
import { NextStep } from './next-step'
import { complaintPath } from './paths'
import { happened, STATUS, who } from './words'
import { WorkOrderPanel } from './work-order'

type Open = 'update' | 'cancel' | 'duplicate' | Question | null

const ASKED: Record<Schemas['InformationRequestKind'], string> = {
  complaint_clarification: 'Asked the customer',
  completion_details: 'Asked the technician for missing details',
  report_correction: 'Asked the technician to change the report',
  resolution_confirmation: 'Asked the customer whether it is fixed',
}

export function ComplaintDetail({ complaint }: { complaint: Complaint }) {
  // Not derived from what is allowed: a dialog stays open when somebody else was faster.
  const [open, setOpen] = useState<Open>(null)
  const close = () => setOpen(null)
  const can = (action: Schemas['ComplaintAction']) => complaint.allowed_actions.includes(action)
  const { related, cancel_reason_text } = complaint
  const questions = complaint.information_requests
  const canWithdraw = ({ id }: Question) =>
    questions.some((one) => one.id === id && one.allowed_actions.includes('cancel_question'))

  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
      <div className="flex min-w-0 flex-col gap-8">
        <div className="flex flex-col gap-3">
          <Journey complaint={complaint} />
          <NextStep complaint={complaint} />
          {related.duplicate_of && (
            <p>
              Duplicate of{' '}
              <Link
                className="font-medium underline"
                to={complaintPath(related.duplicate_of.complaint_id)}
              >
                {related.duplicate_of.display_reference}
              </Link>
            </p>
          )}
          {cancel_reason_text && (
            <p className="wrap-anywhere whitespace-pre-wrap">Reason: {cancel_reason_text}</p>
          )}
        </div>

        {questions.length > 0 && (
          <Section title="Open questions">
            <ul className="flex flex-col gap-3">
              {questions.map((question) => (
                <li
                  key={question.id}
                  className="flex flex-col items-start gap-2 rounded-2xl border bg-card p-4"
                >
                  <p className="text-sm text-muted-foreground">
                    {ASKED[question.kind]} · <DateTime at={question.created_at} />
                  </p>
                  <p className="wrap-anywhere whitespace-pre-wrap">{question.prompt}</p>
                  {canWithdraw(question) && (
                    <Button variant="outline" onClick={() => setOpen(question)}>
                      Withdraw question
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </Section>
        )}

        <div className="flex flex-col gap-4">
          <Problem complaint={complaint} more={staffFacts(complaint)} />
          <div className="flex flex-col gap-2 empty:hidden sm:flex-row sm:flex-wrap">
            <OpenChatButton
              area="admin"
              about={{ complaintId: complaint.complaint_id }}
              variant="outline"
            >
              Chat about this complaint
            </OpenChatButton>
            {can('update') && (
              <Button variant="outline" onClick={() => setOpen('update')}>
                Change priority or severity
              </Button>
            )}
            {can('mark_duplicate') && (
              <Button variant="outline" onClick={() => setOpen('duplicate')}>
                Mark as duplicate
              </Button>
            )}
            {can('cancel_as_admin') && (
              <Button variant="destructive" onClick={() => setOpen('cancel')}>
                Cancel complaint
              </Button>
            )}
          </div>
        </div>
        <Notes notes={complaint.notes} />
        <FilesSection complaintId={complaint.complaint_id} />
        <CompletionReports
          complaintId={complaint.complaint_id}
          title="What the customer sees of the work"
          withUnfinished
          footer={({ finished_at }) =>
            !finished_at && (
              <p className="text-sm text-muted-foreground">
                The customer does not see this, because the job is not finished.
              </p>
            )
          }
        />
        {complaint.work_orders.toReversed().map(({ work_order_id, display_reference }) => (
          <WorkOrderPanel key={work_order_id} id={work_order_id} reference={display_reference} />
        ))}
      </div>

      <div className="flex min-w-0 flex-col gap-8">
        <Related related={related} pathTo={complaintPath} statuses={STATUS} />
        <History complaintId={complaint.complaint_id} happened={happened} who={who} />
      </div>

      {open === 'update' && <UpdateDialog complaint={complaint} onClose={close} />}
      {open === 'cancel' && <CancelDialog complaint={complaint} onClose={close} />}
      {open === 'duplicate' && <DuplicateDialog complaint={complaint} onClose={close} />}
      {typeof open === 'object' && open && (
        <WithdrawDialog question={open} allowed={canWithdraw(open)} onClose={close} />
      )}
    </div>
  )
}
