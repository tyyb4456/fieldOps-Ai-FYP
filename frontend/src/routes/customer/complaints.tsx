import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { useComplaints } from '@/features/complaints/queries'
import { ComplaintCards } from '@/features/customer/complaint-card'
import { useFilters } from '@/lib/use-filters'
import { cn } from '@/lib/utils'
import { ReportButton } from './home'

const STATES = [
  ['open', 'Open'],
  ['finished', 'Finished'],
] as const

export function CustomerComplaints() {
  const [parameters, filter] = useFilters()
  const state = parameters.get('state') === 'finished' ? 'finished' : 'open'
  const text = parameters.get('q') ?? ''
  const query = useComplaints({ mine: true, state, q: text || undefined })

  return (
    <Page title="Complaints" action={<ReportButton />}>
      <div className="mb-6 flex flex-col gap-4">
        <SearchField
          label="Search by number or words"
          value={text}
          onChange={(next) => filter({ q: next })}
        />
        <div role="group" aria-label="Which complaints" className="flex rounded-lg bg-muted p-1">
          {STATES.map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={state === value}
              onClick={() => filter({ state: value === 'open' ? '' : value })}
              className={cn(
                'min-h-11 flex-1 rounded-md px-3 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-9',
                state === value ? 'bg-background font-medium shadow-sm' : 'hover:bg-background/60',
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <QueryState
        query={query}
        isEmpty={(items) => items.length === 0}
        empty={
          <EmptyState
            title={
              text
                ? 'Nothing was found'
                : `You have no ${state === 'open' ? 'open' : 'finished'} complaints`
            }
          >
            {text &&
              `No ${state} complaint fits “${text}”. Try other words, or look at the others.`}
          </EmptyState>
        }
      >
        {(items) => (
          <>
            <ComplaintCards complaints={items} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </Page>
  )
}
