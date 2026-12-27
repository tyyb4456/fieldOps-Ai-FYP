import type { ReactNode } from 'react'
import { DateOnly } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Equipment } from '@/features/complaints/problem'
import { FileCards } from '@/features/files/saved-files'
import { Lines } from '@/features/work-orders/report'
import { OUTCOMES } from '@/features/work-orders/words'
import { useCompletionReports, type CompletionReport } from './queries'

interface CompletionReportViewProps {
  report: CompletionReport
  /** With the reference and the equipment, where the page does not show them already. */
  isWhole?: boolean
}

/** What was done, as the customer reads it. */
export function CompletionReportView({ report, isWhole = false }: CompletionReportViewProps) {
  const { equipment, finished_at } = report
  const lists = [
    ['Work done', report.work_performed],
    ['Parts used', report.parts_used],
    ['What was seen', report.observations],
  ] as const
  const facts: Fact[] = [
    ...(isWhole
      ? [
          { label: 'Reference', value: report.complaint_reference },
          {
            label: 'Equipment',
            value: equipment ? <Equipment asset={equipment} /> : 'Not on the list',
          },
        ]
      : []),
    { label: 'Result', value: <StatusBadge {...OUTCOMES[report.outcome]} /> },
    ...(finished_at ? [{ label: 'Finished', value: <DateOnly at={finished_at} /> }] : []),
    ...lists
      .filter(([, texts]) => texts.length > 0)
      .map(([label, texts]) => ({ label, value: <Lines texts={texts} /> })),
  ]
  return (
    <div className="flex flex-col gap-4">
      <Facts facts={facts} />
      {report.files.length > 0 && <FileCards files={report.files} showBy={false} />}
    </div>
  )
}

interface CompletionReportsProps {
  complaintId: string
  title: string
  /** Below each one. */
  footer: (report: CompletionReport) => ReactNode
  /** Also one that the customer cannot see yet. */
  withUnfinished?: boolean
}

/** Nothing at all when there is no report. Most complaints have none for a long time. */
export function CompletionReports({
  complaintId,
  title,
  footer,
  withUnfinished = false,
}: CompletionReportsProps) {
  const query = useCompletionReports(complaintId)
  const reports = (query.data ?? []).filter(({ finished_at }) => withUnfinished || finished_at)
  if (reports.length === 0 && !query.error) return null
  return (
    <Section title={title}>
      <QueryState query={query}>
        {() => (
          <ul className="flex flex-col gap-8">
            {reports.map((report) => (
              <li key={report.report_id} className="flex flex-col gap-3">
                <CompletionReportView report={report} />
                {footer(report)}
              </li>
            ))}
          </ul>
        )}
      </QueryState>
    </Section>
  )
}
