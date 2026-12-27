import { useInfiniteQuery, type QueryKey } from '@tanstack/react-query'
import type { ApiError } from '@/lib/api/errors'

interface Page<Item> {
  items: Item[]
  next_cursor: string | null
}

const itemsOf = <Item>(pages: Page<Item>[]) => pages.flatMap(({ items }) => items)

/**
 * A list that the API gives in pages. `data` has the items of every page loaded so far.
 * `refreshAfter` (in milliseconds) loads it again by itself, as long as the items need it.
 */
export function usePages<Item>(
  queryKey: QueryKey,
  load: (cursor: string | undefined, signal: AbortSignal) => Promise<Page<Item>>,
  options: {
    refetchInterval?: number
    refreshAfter?: (items: Item[]) => number | false
    staleTime?: number
  } = {},
) {
  const { refetchInterval, refreshAfter, staleTime } = options
  return useInfiniteQuery<Page<Item>, ApiError, Item[], QueryKey, string | undefined>({
    queryKey,
    queryFn: ({ pageParam, signal }) => load(pageParam, signal),
    initialPageParam: undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: ({ state }) =>
      refreshAfter?.(itemsOf(state.data?.pages ?? [])) ?? refetchInterval ?? false,
    staleTime,
    select: ({ pages }) => itemsOf(pages),
  })
}
