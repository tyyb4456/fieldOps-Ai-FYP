import { useRef, type FormEventHandler, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { FormError } from './form-error'

interface FormDialogProps {
  title: string
  description?: ReactNode
  submitLabel: string
  destructive?: boolean
  /** False: somebody was faster, and the backend no longer offers this. */
  allowed?: boolean
  error: string | null
  /** Why it cannot be sent yet, for example while files are on their way. */
  wait?: string | null
  isPending: boolean
  onSubmit: FormEventHandler<HTMLFormElement>
  onClose: () => void
  children?: ReactNode
}

/**
 * A change that needs some words or a confirmation.
 *
 * The page decides when it is open, and not whether the change is still allowed. So it stays
 * open after a conflict, with everything that the person typed.
 */
export function FormDialog({
  title,
  description,
  submitLabel,
  destructive = false,
  allowed = true,
  error,
  wait = null,
  isPending,
  onSubmit,
  onClose,
  children,
}: FormDialogProps) {
  const opener = useRef(document.activeElement)
  // After sending, the latest state is loaded before the dialog closes. That is no conflict.
  const tooLate = !allowed && !isPending

  return (
    <Dialog open onOpenChange={(open) => !open && !isPending && onClose()}>
      <DialogContent
        {...(description ? {} : { 'aria-describedby': undefined })}
        // A tap beside the dialog must not throw away what was typed.
        onInteractOutside={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          // The button that opened it may be gone, because the action is done.
          const back = opener.current?.isConnected ? opener.current : null
          const page = document.getElementById('chat') ?? document.getElementById('content')
          ;((back ?? page) as HTMLElement | null)?.focus()
        }}
      >
        <DialogTitle>{title}</DialogTitle>
        {description && <DialogDescription>{description}</DialogDescription>}
        <form
          noValidate
          onSubmit={(event) => {
            // A dialog can be opened from a form. That one must not be sent with it.
            event.stopPropagation()
            onSubmit(event)
          }}
          className="flex min-w-0 flex-col gap-4"
        >
          {children}
          <FormError>{error}</FormError>
          {wait && !tooLate && (
            <p role="status" className="text-sm text-muted-foreground">
              {wait}
            </p>
          )}
          {tooLate && (
            <p role="status" className="rounded-lg bg-muted px-4 py-3">
              This is not possible any more, because something has changed. Your text is still here,
              so you can copy it.
            </p>
          )}
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
            <Button type="button" variant="outline" disabled={isPending} onClick={onClose}>
              Close
            </Button>
            <Button
              type="submit"
              variant={destructive ? 'destructive' : 'default'}
              disabled={isPending || tooLate || wait !== null}
            >
              {isPending ? 'Sending…' : submitLabel}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
