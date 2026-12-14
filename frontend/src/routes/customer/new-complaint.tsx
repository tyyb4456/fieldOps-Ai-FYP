import { useSearchParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { useComplaint } from '@/features/complaints/queries'
import { ReportForm } from '@/features/customer/report-form'

export function NewComplaint() {
  const [parameters] = useSearchParams()
  const followUp = parameters.get('follow_up')
  const earlier = useComplaint(followUp)
  return (
    <Page title="Report a problem">
      {followUp ? (
        <QueryState query={earlier}>
          {(complaint) => <ReportForm key={followUp} followUpOf={complaint} />}
        </QueryState>
      ) : (
        <ReportForm followUpOf={null} />
      )}
    </Page>
  )
}
