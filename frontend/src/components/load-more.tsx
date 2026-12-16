import { useEffect, useRef } from 'react'
import { Button } from '@/components/ui/button'

interface LoadMoreProps {
  query: {
    hasNextPage: boolean
    isFetchingNextPage: boolean
    fetchNextPage: () => Promise<unknown>
  }
  label?: string
  /** What a screen reader hears when there is no more. */
  end?: string
}

/** Below a list that comes in pages. */
export function LoadMore({
  query,
  label = 'Load more',
  end: endText = 'This is the end of the list.',
}: LoadMoreProps) {
  const { hasNextPage, isFetchingNextPage } = query
  const end = useRef<HTMLParagraphElement>(null)
  const asked = useRef(false)

  // The button had the focus. Without it, the keyboard would start at the top again.
  useEffect(() => {
    if (asked.current && !hasNextPage) end.current?.focus()
  }, [hasNextPage])

  if (!hasNextPage) {
    return (
      <p ref={end} tabIndex={-1} className="sr-only">
        {endText}
      </p>
    )
  }
  return (
    <Button
      type="button"
      variant="outline"
      className="mt-4 w-full"
      aria-busy={isFetchingNextPage}
      onClick={() => {
        asked.current = true
        if (!isFetchingNextPage) void query.fetchNextPage()
      }}
    >
      {isFetchingNextPage ? 'Loading…' : label}
    </Button>
  )
}
