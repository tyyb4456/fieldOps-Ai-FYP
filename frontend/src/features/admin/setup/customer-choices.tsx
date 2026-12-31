import { useState } from 'react'
import { Choice, ChoiceField } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { LoadMore } from '@/components/load-more'
import { SearchField } from '@/components/search-field'
import { LoadingState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { useCustomer, useCustomers, type Customer } from './queries'

type Chosen = Pick<Customer, 'id' | 'name' | 'account_ref'>

interface CustomerChoicesProps {
  name: string
  chosen: Chosen | null
  error?: string
  /** Without customers that are switched off. They can still get equipment on their own page. */
  onlyActive?: boolean
  onChoose: (customer: Chosen) => void
}

/** One customer out of many. There can be too many for a simple list. */
export function CustomerChoices({
  name,
  chosen,
  error,
  onlyActive = false,
  onChoose,
}: CustomerChoicesProps) {
  const [text, setText] = useState('')
  const query = useCustomers({ q: text || undefined, status: onlyActive ? 'active' : undefined })
  const option = (customer: Chosen) => (
    <Choice
      key={customer.id}
      name={name}
      value={customer.id}
      title={customer.name}
      detail={customer.account_ref ?? undefined}
      checked={customer.id === chosen?.id}
      onChange={() => onChoose(customer)}
    />
  )
  return (
    <>
      <SearchField label="Search customers" value={text} onChange={setText} />
      <ChoiceField label="Which customer?" error={error}>
        {/* What was chosen stays on the screen, whatever the search finds. */}
        {chosen && option(chosen)}
        <QueryState
          query={query}
          loading={<LoadingState rows={2} />}
          isEmpty={(customers) => customers.length === 0}
          empty={
            <p className="py-2 text-muted-foreground">
              {text ? `Nothing was found for “${text}”.` : 'There are no customers yet.'}
            </p>
          }
        >
          {(customers) => (
            <>
              {customers.filter(({ id }) => id !== chosen?.id).map(option)}
              <LoadMore query={query} label="Show more customers" />
            </>
          )}
        </QueryState>
      </ChoiceField>
    </>
  )
}

interface CustomerFilterProps {
  /** An ID, or empty for all. */
  value: string
  onChange: (customerId: string) => void
}

/** Looks like the other filters, and opens a search. */
export function CustomerFilter({ value, onChange }: CustomerFilterProps) {
  const [isOpen, setOpen] = useState(false)
  const { data, error } = useCustomer(value, { enabled: value !== '' })
  const current = value ? (data?.name ?? (error ? 'Not found' : 'Loading…')) : 'All'
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <span aria-hidden className="text-sm leading-none font-medium">
        Customer
      </span>
      <div className="flex gap-2">
        <Button
          variant="outline"
          aria-label={`Customer: ${current}`}
          className="min-w-0 flex-1 justify-start rounded-lg border-input font-normal"
          onClick={() => setOpen(true)}
        >
          <span className="truncate">{current}</span>
        </Button>
        {value && (
          <Button variant="outline" aria-label="Show all customers" onClick={() => onChange('')}>
            All
          </Button>
        )}
      </div>
      {isOpen && (
        <FilterDialog chosen={data ?? null} onChange={onChange} onClose={() => setOpen(false)} />
      )}
    </div>
  )
}

interface FilterDialogProps {
  chosen: Chosen | null
  onChange: (customerId: string) => void
  onClose: () => void
}

function FilterDialog({ chosen: first, onChange, onClose }: FilterDialogProps) {
  const [chosen, setChosen] = useState(first)
  return (
    <FormDialog
      title="Equipment of one customer"
      submitLabel="Show"
      error={null}
      isPending={false}
      onSubmit={(event) => {
        event.preventDefault()
        onClose()
        onChange(chosen?.id ?? '')
      }}
      onClose={onClose}
    >
      <CustomerChoices name="customer-filter" chosen={chosen} onChoose={setChosen} />
    </FormDialog>
  )
}
