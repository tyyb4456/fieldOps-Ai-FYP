import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { useComplaint } from '@/features/complaints/queries'
import { ComplaintDetail } from '@/features/customer/complaint-detail'

export function CustomerComplaint() {
  const { complaintId = '' } = useParams()
  const query = useComplaint(complaintId)
  return (
    <Page title={query.data?.display_reference ?? 'Complaint'}>
      <QueryState query={query}>
        {/* Nothing of another complaint stays open. */}
        {(complaint) => <ComplaintDetail key={complaint.complaint_id} complaint={complaint} />}
      </QueryState>
    </Page>
  )
}
