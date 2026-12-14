import type { Schemas } from '@/lib/api/client'

export const KINDS: Record<Schemas['TimeOffKind'], string> = {
  leave: 'Holiday or leave',
  sick: 'Sick',
  training: 'Training',
  other: 'Something else',
}
