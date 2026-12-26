import { Badge } from '@/components/ui/badge'
import { Section } from '@/components/section'
import { Sources } from '@/features/knowledge/sources'
import type { Schemas } from '@/lib/api/client'
import { CONFIDENCE, INVESTIGATION } from './words'

type Report = Schemas['InvestigationOut']
type Finding = Schemas['FindingOut']

interface InvestigationProps {
  report: Report
  /** Said above it, for somebody who has to work with it. */
  note?: string
}

/** A short look at the job before choosing somebody. Advice only: it decides nothing. */
export function Investigation({ report, note }: InvestigationProps) {
  const { status, summary, safety_cautions, hypotheses, recommended_checks, confidence } = report
  return (
    <Section title="Investigation">
      <div className="flex flex-col gap-3">
        {note && <p className="text-sm text-muted-foreground">{note}</p>}
        <p className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{INVESTIGATION[status]}</Badge>
          {confidence && (
            <span className="text-sm text-muted-foreground">{CONFIDENCE[confidence]}</span>
          )}
        </p>
        <p className="wrap-anywhere whitespace-pre-wrap">{summary}</p>
        {/* Safety first, because somebody may get hurt. */}
        <Findings title="Safety" items={safety_cautions} />
        <Findings title="Possible causes" items={hypotheses} />
        <Findings title="What to check" items={recommended_checks} />
        {status === 'completed' && report.searches > 0 && hypotheses.length === 0 && (
          <p className="text-sm text-muted-foreground">
            No approved document about this problem was found.
          </p>
        )}
      </div>
    </Section>
  )
}

function Findings({ title, items }: { title: string; items: Finding[] }) {
  if (items.length === 0) return null
  return (
    <div>
      <h3 className="font-medium">{title}</h3>
      <ul className="list-disc pl-5">
        {items.map((item) => (
          <li key={item.text} className="wrap-anywhere">
            {item.text}
            {item.sources.length === 0 ? (
              <span className="text-sm text-muted-foreground"> (no source)</span>
            ) : (
              <Sources sources={item.sources} />
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}
