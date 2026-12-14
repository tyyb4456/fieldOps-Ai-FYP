import { Badge } from '@/components/ui/badge'

/** `attention` (amber) is only for what waits for this person (Doc 10 §15). */
export type Tone = 'neutral' | 'attention' | 'success' | 'danger' | 'ended'

export interface StatusWords {
  label: string
  tone: Tone
}

const VARIANTS = {
  neutral: 'secondary',
  attention: 'attention',
  success: 'success',
  danger: 'destructive',
  ended: 'outline',
} as const

/** The words say the status. The color only repeats it. */
export function StatusBadge({ label, tone }: StatusWords) {
  return <Badge variant={VARIANTS[tone]}>{label}</Badge>
}
