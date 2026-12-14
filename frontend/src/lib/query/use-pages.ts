import { useInfiniteQuery, type QueryKey } from '@tanstack/react-query'
import type { ApiError } from '@/lib/api/errors'

interface Page<Item> {
  items: Item[]
  next_cursor: string | null
}

/** A list that the API gives in pages. `data` has the items of every page loaded so far. */
export function usePages<Item>(
  queryKey: QueryKey,
  load: (cursor: string | undefined, signal: AbortSignal) => Promise<Page<Item>>,
  options: { refetchInterval?: number } = {},
) {
  return useInfiniteQuery<Page<Item>, ApiError, Item[], QueryKey, string | undefined>({
    queryKey,
    queryFn: ({ pageParam, signal }) => load(pageParam, signal),
    initialPageParam: undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    ...options,
    select: ({ pages }) => pages.flatMap(({ items }) => items),
  })
}
