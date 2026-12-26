import { Printer } from 'lucide-react'
import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { complaintPath } from '@/features/customer/paths'
import { useSession } from '@/features/identity/session'
import { CompletionReportView } from '@/features/reports/completion-report'
import { useCompletionReports } from '@/features/reports/queries'

/** One finished job on a page of its own, made for paper. The browser saves it as a PDF too. */
export function CustomerReport() {
  const { complaintId = '', reportId = '' } = useParams()
  const { organization } = useSession()
  const query = useCompletionReports(complaintId)
  const report = query.data?.find(({ report_id }) => report_id === reportId)
  return (
    <Page
      title={report ? `What we did · ${report.complaint_reference}` : 'What we did'}
      back={{ to: complaintPath(complaintId), label: report?.complaint_reference ?? 'Complaint' }}
      action={
        report && (
          <Button className="print:hidden" variant="outline" onClick={() => window.print()}>
            <Printer aria-hidden />
            Print or save as PDF
          </Button>
        )
      }
    >
      <QueryState query={query}>
        {() =>
          report ? (
            <div className="flex flex-col gap-4">
              <p className="font-medium">{organization.name}</p>
              <CompletionReportView report={report} isWhole />
            </div>
          ) : (
            <p>There is no such report.</p>
          )
        }
      </QueryState>
    </Page>
  )
}
