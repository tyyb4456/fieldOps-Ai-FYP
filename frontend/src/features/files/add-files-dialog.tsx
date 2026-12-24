import { useRef } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { FilePicker } from './file-picker'
import type { Target } from './queries'
import { useUploads } from './use-uploads'

interface AddFilesDialogProps {
  target: Target
  title: string
  /** Who can see them. */
  description: string
  /** False: somebody changed something, and the backend no longer takes files here. */
  allowed: boolean
  /** `added`: at least one file was saved while it was open. */
  onClose: (added: boolean) => void
}

/** Each file is saved as soon as it is sent. Closing keeps what was sent. */
export function AddFilesDialog({
  target,
  title,
  description,
  allowed,
  onClose,
}: AddFilesDialogProps) {
  const opener = useRef(document.activeElement)
  const uploads = useUploads({ target, draft: false })
  const { busy, sent, total } = uploads
  const close = () => onClose(sent > 0)
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && close()}>
      <DialogContent
        onInteractOutside={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          const back = opener.current?.isConnected ? opener.current : null
          ;((back ?? document.getElementById('content')) as HTMLElement | null)?.focus()
        }}
      >
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>{description}</DialogDescription>
        <div className="flex min-w-0 flex-col gap-4">
          <FilePicker uploads={uploads} disabled={!allowed} />
          {!allowed && (
            <p role="status" className="rounded-lg bg-muted px-4 py-3">
              Photos and files cannot be added any more, because something has changed.
            </p>
          )}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button
              type="button"
              variant={total ? 'default' : 'outline'}
              disabled={busy}
              onClick={close}
            >
              {busy ? 'Sending…' : total ? 'Done' : 'Close'}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
