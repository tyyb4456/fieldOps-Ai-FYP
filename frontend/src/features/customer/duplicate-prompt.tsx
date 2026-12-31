import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { DateOnly } from '@/components/date-time'
import { ErrorState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { useComplaint } from '@/features/complaints/queries'
import { cn } from '@/lib/utils'
import { complaintPath } from './paths'
import { NoteDialog, ReopenDialog } from './dialogs'
import type { Similar } from './queries'
import { MATCHES, STATUS } from './words'

interface DuplicatePromptProps {
  candidates: Similar[]
  /** The report was sent, and nothing was created. Now it waits for a decision. */
  refused: boolean
  /** Moves into the note or the reason, so nobody types it again. */
  description: string
  isPending: boolean
  onFollowUp: (complaint: Similar) => void
  onDifferent: () => void
}

/** The problem may be known already. What is possible with the old one comes from the API. */
export function DuplicatePrompt({
  candidates,
  refused,
  description,
  isPending,
  onFollowUp,
  onDifferent,
}: DuplicatePromptProps) {
  const navigate = useNavigate()
  const panel = useRef<HTMLElement>(null)
  const [note, setNote] = useState<Similar | null>(null)
  const [reopenId, setReopenId] = useState<string | null>(null)
  // Reopening needs its version, which the candidate does not have.
  const reopen = useComplaint(reopenId)

  useEffect(() => {
    if (refused) panel.current?.focus()
  }, [refused])

  const show = (id: string) => void navigate(complaintPath(id))
  return (
    <>
      {candidates.length > 0 && (
        <section
          ref={panel}
          tabIndex={-1}
          aria-labelledby="duplicates"
          className={cn(
            'flex flex-col gap-4 rounded-lg p-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50',
            refused ? 'bg-attention text-attention-foreground' : 'bg-muted',
          )}
        >
          <div>
            <h2 id="duplicates" className="text-lg font-semibold">
              Is it one of these?
            </h2>
            <p>
              {refused
                ? 'Nothing was sent yet. Your text is still here. Tell us whether this is the same problem.'
                : 'You told us about this equipment before. If it is the same problem, go on with the old complaint.'}
            </p>
          </div>
          <ul className="flex flex-col gap-3">
            {candidates.map((candidate) => {
              const { complaint_id: id, display_reference: reference, allowed_actions } = candidate
              return (
                <li key={id} className="rounded-2xl border bg-card p-4 text-card-foreground">
                  <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                    <h3 className="font-medium">{reference}</h3>
                    <StatusBadge {...STATUS[candidate.status]} />
                  </div>
                  <p className="mt-1 line-clamp-3 wrap-anywhere">{candidate.description}</p>
                  <p className="mt-1 text-sm text-muted-foreground">
                    <DateOnly at={candidate.created_at} /> · {MATCHES[candidate.match_reason]}
                  </p>
                  <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                    {candidate.match_reason === 'awaiting_confirmation_same_asset' && (
                      <Button asChild>
                        <Link to={complaintPath(id)}>Answer in {reference}</Link>
                      </Button>
                    )}
                    {allowed_actions.includes('add_note') && (
                      <Button type="button" variant="outline" onClick={() => setNote(candidate)}>
                        Add details to {reference}
                      </Button>
                    )}
                    {allowed_actions.includes('reopen') && (
                      <Button
                        type="button"
                        variant="outline"
                        disabled={reopenId === id && reopen.isLoading}
                        onClick={() => setReopenId(id)}
                      >
                        Reopen {reference}
                      </Button>
                    )}
                    {allowed_actions.includes('report_again') && (
                      <Button type="button" variant="outline" onClick={() => onFollowUp(candidate)}>
                        Follow up {reference}
                      </Button>
                    )}
                  </div>
                </li>
              )
            })}
          </ul>
          {reopen.error && !reopen.data && (
            <ErrorState error={reopen.error} onRetry={() => void reopen.refetch()} />
          )}
          <Button
            type="button"
            variant={refused ? 'default' : 'outline'}
            className="sm:self-start"
            disabled={isPending}
            onClick={onDifferent}
          >
            {refused ? 'No, report it anyway' : 'No, it’s a different problem'}
          </Button>
        </section>
      )}
      {/* Not inside the list: an open dialog outlives the complaint that leaves it. */}
      {note && (
        <NoteDialog
          complaint={
            candidates.find(({ complaint_id }) => complaint_id === note.complaint_id) ?? {
              ...note,
              allowed_actions: [],
            }
          }
          startWith={description}
          onClose={() => setNote(null)}
          onDone={() => show(note.complaint_id)}
        />
      )}
      {reopenId && reopen.data && (
        <ReopenDialog
          complaint={reopen.data}
          startWith={description}
          onClose={() => setReopenId(null)}
          onDone={() => show(reopenId)}
        />
      )}
    </>
  )
}
