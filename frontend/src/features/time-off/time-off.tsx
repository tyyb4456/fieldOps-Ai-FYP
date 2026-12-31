import { useState } from 'react'
import { toast } from 'sonner'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { LoadMore } from '@/components/load-more'
import { Section } from '@/components/section'
import { LoadingState, QueryState } from '@/components/states'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { formatDay } from '@/lib/format'
import { describePeriod, usableZone } from '@/lib/time-zone'
import { AddTimeOffDialog } from './add-dialog'
import { useCancelTimeOff, useTimeOff, type TimeOffEntry, type Whose } from './queries'
import { KINDS } from './words'

interface TimeOffProps {
  title: string
  whose: Whose
  mayChange: boolean
}

/** When a technician is away, on their own clock. For themselves, and for an admin. */
export function TimeOff({ title, whose, mayChange }: TimeOffProps) {
  const query = useTimeOff(whose)
  const [isAdding, setAdding] = useState(false)
  // With the entry as it was. The dialog stays open when somebody else was faster.
  const [cancelling, setCancelling] = useState<TimeOffEntry | null>(null)
  const { data } = query
  // The times need the technician's clock, so nothing can be added before it is known.
  const zone = data && usableZone(data.zone)
  return (
    <Section
      title={title}
      action={
        mayChange &&
        zone && (
          <Button variant="outline" onClick={() => setAdding(true)}>
            Add time off
          </Button>
        )
      }
    >
      <QueryState query={query} loading={<LoadingState rows={1} />}>
        {({ entries, zone: ownZone }) => (
          <>
            <p className="mb-3 text-sm text-muted-foreground">
              Times are on the clock of {usableZone(ownZone)}.
            </p>
            {entries.length === 0 ? (
              <p className="text-muted-foreground">There is no time off.</p>
            ) : (
              <ul aria-label={title} className="divide-y rounded-2xl border bg-card">
                {entries.map((entry) => {
                  const when = describe(entry, usableZone(ownZone))
                  return (
                    <li
                      key={entry.id}
                      className="flex items-center justify-between gap-3 px-4 py-3"
                    >
                      <Entry entry={entry} when={when} isOwn={whose === null} />
                      {mayChange && entry.can_cancel && (
                        <Button
                          variant="outline"
                          className="shrink-0"
                          aria-label={`Cancel ${when}`}
                          onClick={() => setCancelling(entry)}
                        >
                          Cancel
                        </Button>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
      {isAdding && zone && (
        <AddTimeOffDialog whose={whose} zone={zone} onClose={() => setAdding(false)} />
      )}
      {cancelling && zone && (
        <CancelDialog
          whose={whose}
          entry={cancelling}
          when={describe(cancelling, zone)}
          allowed={!!data.entries.find(({ id }) => id === cancelling.id)?.can_cancel}
          onClose={() => setCancelling(null)}
        />
      )}
    </Section>
  )
}

const describe = ({ starts_at, ends_at }: TimeOffEntry, zone: string) =>
  describePeriod(zone, starts_at, ends_at, formatDay)

interface EntryProps {
  entry: TimeOffEntry
  when: string
  isOwn: boolean
}

function Entry({ entry: { kind, note, source, cancelled_at }, when, isOwn }: EntryProps) {
  const by = source === 'admin' ? 'Added by an admin' : !isOwn && 'Added by the technician'
  return (
    <div className="min-w-0">
      <p className="flex flex-wrap items-center gap-2 font-medium">
        {when}
        {cancelled_at && <Badge variant="outline">Cancelled</Badge>}
      </p>
      <p className="text-sm text-muted-foreground">
        {[KINDS[kind], by].filter(Boolean).join(' · ')}
      </p>
      {note && <p className="text-sm wrap-anywhere whitespace-pre-wrap">{note}</p>}
    </div>
  )
}

interface CancelDialogProps {
  whose: Whose
  entry: TimeOffEntry
  when: string
  allowed: boolean
  onClose: () => void
}

function CancelDialog({ whose, entry, when, allowed, onClose }: CancelDialogProps) {
  return (
    <ConfirmDialog
      title="Cancel this time off?"
      description={`${when}. New jobs are possible again in this time.`}
      submitLabel="Cancel time off"
      destructive
      allowed={allowed}
      action={useCancelTimeOff(whose)}
      input={() => entry.id}
      onDone={() => void toast.success('The time off was cancelled.')}
      onClose={onClose}
    />
  )
}
