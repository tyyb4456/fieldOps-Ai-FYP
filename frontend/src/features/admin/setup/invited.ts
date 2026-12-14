import { toast } from 'sonner'
import type { Schemas } from '@/lib/api/client'
import { NOT_INVITED_BECAUSE } from './words'

type Result = Schemas['InviteResult']

const SHOWN_NAMES = 5

/**
 * Says for how many it worked, and names everybody who got no invitation. In one message,
 * because a second one would cover the first.
 */
export function tellInvited(results: Result[], nameOf: (userId: string) => string) {
  const queued = results.filter(({ outcome }) => outcome === 'queued')
  const others = results.flatMap(({ user_id, outcome }) =>
    outcome === 'queued' ? [] : [`${nameOf(user_id)} ${NOT_INVITED_BECAUSE[outcome]}`],
  )
  const done =
    queued.length === 1
      ? sentTo(nameOf(queued[0]!.user_id))
      : queued.length > 1 && `${queued.length} people get an invitation.`
  if (others.length === 0) {
    toast.success(done)
    return
  }
  const hidden = others.length - SHOWN_NAMES
  const names = others.slice(0, SHOWN_NAMES).join(', ') + (hidden > 0 ? `, and ${hidden} more` : '')
  toast.warning([done, `Not invited: ${names}.`].filter(Boolean).join(' '), {
    duration: Infinity,
    closeButton: true,
  })
}

const sentTo = (name: string) => `${name} gets an invitation.`

export const tellSent = (name: string) => void toast.success(sentTo(name))

export const tellWithdrawn = (name: string) =>
  void toast.success(`The invitation of ${name} is withdrawn.`)
