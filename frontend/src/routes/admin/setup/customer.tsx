import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { CustomerDetail } from '@/features/admin/setup/customer-detail'
import { setupPath } from '@/features/admin/setup/paths'
import { useCustomer } from '@/features/admin/setup/queries'

export function Customer() {
  const { customerId = '' } = useParams()
  const query = useCustomer(customerId)
  return (
    <Page
      title={query.data?.name ?? 'Customer'}
      back={{ to: setupPath.customers, label: 'Customers' }}
    >
      <QueryState query={query}>
        {(customer) => <CustomerDetail key={customer.id} customer={customer} />}
      </QueryState>
    </Page>
  )
}
