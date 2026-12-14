import { Badge } from '@/components/ui/badge'
import type { Schemas } from '@/lib/api/client'
import { PRIORITIES, SEVERITIES } from './words'

/** Only a safety risk stands out. */
export function Severity({ severity }: { severity: Schemas['Severity'] | null }) {
  if (!severity) return 'Not known'
  if (severity !== 'safety_risk') return SEVERITIES[severity]
  return <Badge variant="destructive">{SEVERITIES[severity]}</Badge>
}

/** On a card for the staff: only what is not as usual. */
export function Alerts({
  severity,
  priority,
}: Pick<Schemas['ComplaintInfo'], 'severity' | 'priority'>) {
  return (
    <>
      {severity === 'safety_risk' && <Severity severity={severity} />}
      {priority && priority !== 'normal' && (
        <Badge variant="outline">{PRIORITIES[priority].label} priority</Badge>
      )}
    </>
  )
}
