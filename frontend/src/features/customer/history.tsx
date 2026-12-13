import { DateTime } from '@/components/date-time'
import { LoadMore } from '@/components/load-more'
import { QueryState } from '@/components/states'
import { useTimeline } from '@/features/complaints/queries'
import type { Schemas } from '@/lib/api/client'
import { happened } from './words'

/** Never a name of the staff, also when this person is an admin as well. */
function who({ by, actor_name }: Schemas['TimelineItem']) {
  if (by === 'staff') return 'Our team'
  if (by === 'system') return 'Automatically'
  return actor_name ?? 'Customer'
}

export function History({ complaintId }: { complaintId: string }) {
  const query = useTimeline(complaintId)
  return (
    <section aria-labelledby="history">
      <h2 id="history" className="mb-4 text-lg font-semibold">
        History
      </h2>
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
    </section>
  )
}
