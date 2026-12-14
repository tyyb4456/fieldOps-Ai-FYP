import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { ComplaintDetail } from '@/features/admin/complaint-detail'
import { useFollowedComplaint } from '@/features/admin/queries'

export function AdminComplaint() {
  const { complaintId = '' } = useParams()
  const query = useFollowedComplaint(complaintId)
  return (
    <Page title={query.data?.display_reference ?? 'Complaint'}>
      <QueryState query={query}>
        {/* Nothing of another complaint stays open. */}
        {(complaint) => <ComplaintDetail key={complaint.complaint_id} complaint={complaint} />}
      </QueryState>
    </Page>
  )
}
