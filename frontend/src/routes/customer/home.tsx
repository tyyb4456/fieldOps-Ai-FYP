import { Link } from 'react-router'
import { DateOnly } from '@/components/date-time'
import { Page } from '@/components/layout/page'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { useComplaints } from '@/features/complaints/queries'
import { ComplaintCards } from '@/features/customer/complaint-card'
import { complaintPath } from '@/features/customer/paths'
import { useOpenQuestions } from '@/features/questions/queries'
import { Waiting, WaitingCard } from '@/features/questions/waiting'

const RECENT = 5

export const ReportButton = () => (
  <Button asChild size="lg">
    <Link to="/customer/complaints/new">Report a problem</Link>
  </Button>
)

export function CustomerHome() {
  const questions = useOpenQuestions('customer')
  const recent = useComplaints({ mine: true, limit: RECENT })
  return (
    <Page title="Home" action={<ReportButton />}>
      <div className="flex flex-col gap-10">
        <Waiting query={questions}>
          {({ id, kind, complaint_id, complaint_reference, prompt, due_at }) =>
            kind === 'resolution_confirmation' ? (
              <WaitingCard
                key={id}
                to={complaintPath(complaint_id)}
                title={`Is it fixed? · ${complaint_reference}`}
              >
                {due_at && (
                  <>
                    Please answer by <DateOnly at={due_at} />.
                  </>
                )}
              </WaitingCard>
            ) : (
              <WaitingCard
                key={id}
                to={complaintPath(complaint_id)}
                title={`We have a question · ${complaint_reference}`}
              >
                {prompt}
              </WaitingCard>
            )
          }
        </Waiting>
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
