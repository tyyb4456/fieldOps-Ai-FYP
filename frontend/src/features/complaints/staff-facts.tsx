import type { Fact } from '@/components/facts'
import { StatusBadge } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'
import { PRIORITIES } from './words'

/** What customers never read. */
export function staffFacts({
  priority,
  reopen_count: times,
}: Pick<Schemas['ComplaintInfo'], 'priority' | 'reopen_count'>): Fact[] {
  return [
    ...(priority ? [{ label: 'Priority', value: <StatusBadge {...PRIORITIES[priority]} /> }] : []),
    ...(times > 0 ? [{ label: 'Reopened', value: times === 1 ? 'Once' : `${times} times` }] : []),
  ]
}
