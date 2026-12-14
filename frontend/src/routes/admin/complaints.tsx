import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { ComplaintList } from '@/features/admin/complaint-list'
import { FINISHED, STATUS } from '@/features/admin/words'
import { useComplaints } from '@/features/complaints/queries'
import { PRIORITIES } from '@/features/complaints/words'
import type { Schemas } from '@/lib/api/client'
import { oneOf, useFilters } from '@/lib/use-filters'

type Status = Schemas['ComplaintStatus']

const STATES = [
  ['open', 'Open'],
  ['finished', 'Finished'],
  ['all', 'Open and finished'],
] as const
type State = (typeof STATES)[number][0]

const STATUSES = Object.keys(STATUS) as Status[]
const PRIORITY_NAMES = Object.keys(PRIORITIES) as Schemas['Priority'][]
const ALL = ['', 'All'] as const

/** So that two filters never exclude each other. */
const statusesOf = (state: State) =>
  STATUSES.filter(
    (status) => state === 'all' || FINISHED.includes(status) === (state === 'finished'),
  )

export function AdminComplaints() {
  const [parameters, filter] = useFilters()
  const state =
    oneOf(
      parameters.get('state'),
      STATES.map(([value]) => value),
    ) ?? 'open'
  const status = oneOf(parameters.get('status'), statusesOf(state))
  const priority = oneOf(parameters.get('priority'), PRIORITY_NAMES)
  const text = parameters.get('q') ?? ''
  const query = useComplaints({
    state: state === 'all' ? undefined : state,
    status,
    priority,
    q: text || undefined,
  })
  const isFiltered = !!(text || status || priority)

  return (
    <Page title="Complaints">
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-[2fr_1fr_1fr_1fr]">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by number, words or customer"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <FilterSelect
          label="Show"
          value={state}
          options={STATES}
          onChange={(next) =>
            filter({
              state: next === 'open' ? '' : next,
              status: status && statusesOf(next as State).includes(status) ? status : '',
            })
          }
        />
        <FilterSelect
          label="Status"
          value={status ?? ''}
          options={[ALL, ...statusesOf(state).map((one) => [one, STATUS[one].label] as const)]}
          onChange={(next) => filter({ status: next })}
        />
        <div className="col-span-2 lg:col-span-1">
          <FilterSelect
            label="Priority"
            value={priority ?? ''}
            options={[ALL, ...PRIORITY_NAMES.map((one) => [one, PRIORITIES[one].label] as const)]}
            onChange={(next) => filter({ priority: next })}
          />
        </div>
      </div>
      <QueryState
        query={query}
        isEmpty={(items) => items.length === 0}
        empty={
          <EmptyState title={isFiltered ? 'Nothing was found' : 'There are no complaints here'}>
            {isFiltered && 'Try other words or other filters.'}
          </EmptyState>
        }
      >
        {(items) => (
          <>
            <ComplaintList complaints={items} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </Page>
  )
}
