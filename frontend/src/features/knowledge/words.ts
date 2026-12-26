import type { Schemas } from '@/lib/api/client'

export const DOC_TYPES: Record<Schemas['DocType'], string> = {
  manual: 'Manual',
  parts: 'Parts list',
}

export const pagesOf = (first: number, last: number) =>
  first === last ? `Page ${first}` : `Pages ${first} to ${last}`
