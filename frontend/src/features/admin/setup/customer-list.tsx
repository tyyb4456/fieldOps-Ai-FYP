import { RecordList, type Column } from '@/components/record-list'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { setupPath } from './paths'
import type { Customer } from './queries'
import { GAPS, inUse } from './words'

/** What is missing. The counts are without people and equipment that are switched off. */
function Gaps({ customer: { status, contact_count, asset_count } }: { customer: Customer }) {
  return (
    <>
      {status === 'inactive' && <StatusBadge {...inUse(false)} />}
      {contact_count === 0 && <Badge variant="outline">{GAPS.no_contacts}</Badge>}
      {asset_count === 0 && <Badge variant="outline">{GAPS.no_assets}</Badge>}
    </>
  )
}

const COLUMNS: Column<Customer>[] = [
  { title: 'Reference', cell: ({ account_ref }) => account_ref },
  {
    title: 'To do',
    cell: (customer) => (
      <div className="flex flex-wrap gap-1">
        <Gaps customer={customer} />
      </div>
    ),
  },
  { title: 'Contact people', cell: ({ contact_count }) => contact_count },
  { title: 'Equipment', cell: ({ asset_count }) => asset_count },
]

const count = (number: number, one: string, many: string) =>
  `${number} ${number === 1 ? one : many}`

export function CustomerList({ customers }: { customers: Customer[] }) {
  return (
    <RecordList
      label="Customers"
      items={customers}
      keyOf={({ id }) => id}
      link={({ id, name }) => ({ to: setupPath.customer(id), text: name })}
      linkTitle="Name"
      columns={COLUMNS}
      card={(customer) => (
        <>
          <p className="text-sm wrap-anywhere text-muted-foreground">
            {[
              customer.account_ref,
              count(customer.contact_count, 'contact person', 'contact people'),
              `${customer.asset_count} equipment`,
            ]
              .filter(Boolean)
              .join(' · ')}
          </p>
          <div className="mt-2 flex flex-wrap gap-1 empty:hidden">
            <Gaps customer={customer} />
          </div>
        </>
      )}
    />
  )
}
