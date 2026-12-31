import { useCallback } from 'react'
import { ErrorState, LoadingState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { useIsWide } from '@/lib/use-is-wide'
import { useOriginal } from './queries'

interface OriginalProps {
  documentId: string
  versionId: string
  page: number
}

const addressOf = (content: Blob, page: number) => {
  const file = URL.createObjectURL(content)
  return { file, page: `${file}#page=${page}` }
}

function openInTab(content: Blob, page: number) {
  const address = addressOf(content, page)
  window.open(address.page, '_blank')
  // The other tab needs a moment to read it.
  setTimeout(() => URL.revokeObjectURL(address.file), 60_000)
}

/** The PDF in the viewer of the browser. Phones have none inside a page, so they open it. */
export function Original({ documentId, versionId, page }: OriginalProps) {
  const { data, error, refetch } = useOriginal({ documentId, versionId })
  const isWide = useIsWide()
  if (error?.status === 404) {
    return (
      <p className="rounded-lg bg-muted px-4 py-3">
        This document cannot be shown in the app. It may have been withdrawn or replaced, or its
        file has something in it that we do not open.
      </p>
    )
  }
  if (error) return <ErrorState error={error} onRetry={() => void refetch()} />
  if (!data) return <LoadingState />
  return (
    <div className="flex flex-col items-start gap-3">
      <Button variant="outline" onClick={() => openInTab(data, page)}>
        Open in a new tab
      </Button>
      {isWide && navigator.pdfViewerEnabled ? (
        // A new frame for each page: some viewers do not follow a change of the address.
        <Frame key={page} content={data} page={page} />
      ) : (
        <p className="text-muted-foreground">Go to page {page} in the document.</p>
      )}
    </div>
  )
}

function Frame({ content, page }: { content: Blob; page: number }) {
  const show = useCallback(
    (frame: HTMLIFrameElement | null) => {
      if (!frame) return
      const address = addressOf(content, page)
      frame.src = address.page
      return () => URL.revokeObjectURL(address.file)
    },
    [content, page],
  )
  return (
    <iframe
      ref={show}
      title="The document"
      className="h-[80vh] w-full rounded-2xl border bg-card"
    />
  )
}
