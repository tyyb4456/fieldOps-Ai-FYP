import { DateTime } from '@/components/date-time'
import { LoadMore } from '@/components/load-more'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import type { Schemas } from '@/lib/api/client'
import { useTimeline } from './queries'

type Entry = Schemas['TimelineItem']

interface HistoryProps {
  complaintId: string
  /** The words of this area: customers never read who of the staff did something. */
  happened: (entry: Entry) => string
  who: (entry: Entry) => string
}

export function History({ complaintId, happened, who }: HistoryProps) {
  const query = useTimeline(complaintId)
  return (
    <Section title="History">
      <QueryState query={query}>
        {(entries) => (
          <>
            <ol className="flex flex-col gap-5 border-l-2 pl-5">
              {entries.map((entry) => (
                <li key={entry.id} className="relative">
                  <span
                    aria-hidden
                    className="absolute top-1.5 -left-[1.6875rem] size-3 rounded-full border-2 border-background bg-primary"
                  />
                  <p className="font-medium">{happened(entry)}</p>
                  <p className="text-sm text-muted-foreground">
                    <DateTime at={entry.at} /> · {who(entry)}
                  </p>
                  {entry.reason && (
                    <p className="mt-1 wrap-anywhere whitespace-pre-wrap">{entry.reason}</p>
                  )}
                </li>
              ))}
            </ol>
            <LoadMore query={query} label="Show later entries" />
          </>
        )}
      </QueryState>
    </Section>
  )
}
