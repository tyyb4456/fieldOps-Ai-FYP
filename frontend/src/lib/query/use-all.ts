import { useQuery, type QueryKey } from '@tanstack/react-query'
import type { ApiError } from '@/lib/api/errors'

/** The most that the API gives at once. */
export const BIGGEST_PAGE = 100

interface Page<Item> {
  items: Item[]
  next_cursor: string | null
}

/** Every page of a short list, for choices in a form. Not for lists that grow without end. */
export function useAll<Item>(
  queryKey: QueryKey,
  load: (cursor: string | undefined, signal: AbortSignal) => Promise<Page<Item>>,
  options: { enabled?: boolean } = {},
) {
  return useQuery<Item[], ApiError>({
    queryKey,
    ...options,
    queryFn: async ({ signal }) => {
      const all: Item[] = []
      let cursor: string | undefined
      do {
        const page = await load(cursor, signal)
        all.push(...page.items)
        cursor = page.next_cursor ?? undefined
      } while (cursor)
      return all
    },
  })
}
