import { Link } from 'react-router'
import { DateOnly } from '@/components/date-time'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { EmptyState, LoadingState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { useComplaints } from '@/features/complaints/queries'
import { ComplaintCards } from '@/features/customer/complaint-card'
import { complaintPath } from '@/features/customer/paths'
import { useOpenQuestions } from '@/features/customer/queries'
import type { Question } from '@/features/questions/use-answer'

const RECENT = 5

export const ReportButton = () => (
  <Button asChild size="lg">
    <Link to="/customer/complaints/new">Report a problem</Link>
  </Button>
)

export function CustomerHome() {
  const questions = useOpenQuestions()
  const recent = useComplaints({ mine: true, limit: RECENT })
  return (
    <Page title="Home" action={<ReportButton />}>
      <div className="flex flex-col gap-10">
        <section aria-labelledby="attention">
          <h2 id="attention" className="mb-3 text-lg font-semibold">
            Needs your attention
          </h2>
          <QueryState
            query={questions}
            loading={<LoadingState rows={1} />}
            isEmpty={(items) => items.length === 0}
            empty={<p className="text-muted-foreground">Nothing waits for you.</p>}
          >
            {(items) => (
              <>
                <ul className="flex flex-col gap-3">
                  {items.map((question) => (
                    <Waiting key={question.id} question={question} />
                  ))}
                </ul>
                <LoadMore query={questions} />
              </>
            )}
          </QueryState>
        </section>
        <section aria-labelledby="recent">
          <div className="mb-3 flex items-center justify-between gap-3">
            <h2 id="recent" className="text-lg font-semibold">
              Recent complaints
            </h2>
            <Button asChild variant="link" className="px-0 md:px-0">
              <Link to="/customer/complaints">See all</Link>
            </Button>
          </div>
          <QueryState
            query={recent}
            isEmpty={(items) => items.length === 0}
            empty={
              <EmptyState title="No complaints yet">
                When something is broken, report it here and follow what happens.
              </EmptyState>
            }
          >
            {(items) => <ComplaintCards complaints={items} />}
          </QueryState>
        </section>
      </div>
    </Page>
  )
}

/** It is answered on the complaint, where the person also sees what it is about. */
function Waiting({ question }: { question: Question }) {
  const isItFixed = question.kind === 'resolution_confirmation'
  return (
    <li className="relative rounded-lg bg-attention p-4 text-attention-foreground has-focus-visible:ring-3 has-focus-visible:ring-ring/50">
      <Link
        to={complaintPath(question.complaint_id)}
        className="font-medium underline-offset-4 outline-none after:absolute after:inset-0 hover:underline"
      >
        {isItFixed ? 'Is it fixed?' : 'We have a question'} · {question.complaint_reference}
      </Link>
      {!isItFixed && <p className="mt-1 line-clamp-2 wrap-anywhere">{question.prompt}</p>}
      {isItFixed && question.due_at && (
        <p className="mt-1">
          Please answer by <DateOnly at={question.due_at} />.
        </p>
      )}
    </li>
  )
}
