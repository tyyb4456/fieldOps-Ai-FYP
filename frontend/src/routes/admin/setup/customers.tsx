import { useState } from 'react'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { AddCustomerDialog } from '@/features/admin/setup/customer-dialogs'
import { CustomerList } from '@/features/admin/setup/customer-list'
import { setupPath } from '@/features/admin/setup/paths'
import { useCustomers, useMayEdit } from '@/features/admin/setup/queries'
import { ALL, GAPS, isShown, SHOWN } from '@/features/admin/setup/words'
import type { Schemas } from '@/lib/api/client'
import { oneOf, useFilters } from '@/lib/use-filters'

const GAP_NAMES = Object.keys(GAPS) as Schemas['CustomerGap'][]

export function Customers() {
  const [parameters, filter] = useFilters()
  const [isAdding, setAdding] = useState(false)
  const mayEdit = useMayEdit()
  const text = parameters.get('q') ?? ''
  const shown = parameters.get('show')
  const missing = oneOf(parameters.get('missing'), GAP_NAMES)
  const active = isShown(shown)
  const query = useCustomers({
    q: text || undefined,
    status: active === undefined ? undefined : active ? 'active' : 'inactive',
    missing,
  })
  const isFiltered = !!(text || shown || missing)

  return (
    <Page
      title="Customers"
      back={{ to: setupPath.home, label: 'Setup' }}
      action={mayEdit && <Button onClick={() => setAdding(true)}>Add customer</Button>}
    >
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-[2fr_1fr_1fr]">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by name or reference"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <FilterSelect
          label="Show"
          value={shown ?? ''}
          options={SHOWN}
          onChange={(show) => filter({ show })}
        />
        <FilterSelect
          label="Missing"
          value={missing ?? ''}
          options={[ALL, ...GAP_NAMES.map((one) => [one, GAPS[one]] as const)]}
          onChange={(next) => filter({ missing: next })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(customers) => customers.length === 0}
        empty={
          isFiltered ? (
            <EmptyState title="Nothing was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="There are no customers yet">
              Add the companies or people that you work for.
            </EmptyState>
          )
        }
      >
        {(customers) => (
          <>
            <CustomerList customers={customers} />
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
      {isAdding && <AddCustomerDialog onClose={() => setAdding(false)} />}
    </Page>
  )
}
