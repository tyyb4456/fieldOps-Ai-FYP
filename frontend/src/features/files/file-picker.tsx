import { useId, useRef } from 'react'
import { Camera, FileText, Paperclip, RotateCw, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { BlobImage } from './blob-image'
import type { Chosen, Uploads } from './use-uploads'
import { ACCEPT, ALLOWED_TEXT, MAX_FILES, size } from './words'

interface FilePickerProps {
  uploads: Uploads
  /** Above the buttons. */
  label?: string
  /** For a new complaint: the files wait until it is saved. */
  waitsFor?: string
  disabled?: boolean
}

/** Take a photo with the camera, or choose photos and PDF files. Each one is sent by itself. */
export function FilePicker({
  uploads,
  label = 'Photos and files',
  waitsFor,
  disabled = false,
}: FilePickerProps) {
  const id = useId()
  const camera = useRef<HTMLInputElement>(null)
  const chooser = useRef<HTMLInputElement>(null)
  const { chosen, choose, total, sent, busy } = uploads
  const full = total >= MAX_FILES

  const take = (input: HTMLInputElement) => {
    if (input.files?.length) choose([...input.files])
    // The same file can be chosen again after it was removed.
    input.value = ''
  }

  return (
    <fieldset className="flex min-w-0 flex-col gap-3" aria-describedby={`${id}-hint`}>
      <legend className="mb-2 text-sm font-medium">
        {label} <span className="font-normal text-muted-foreground">(optional)</span>
      </legend>
      <p id={`${id}-hint`} className="text-sm text-muted-foreground">
        {ALLOWED_TEXT}
        {waitsFor && ` ${waitsFor}`}
      </p>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Button
          type="button"
          variant="outline"
          disabled={disabled || full}
          onClick={() => camera.current?.click()}
        >
          <Camera aria-hidden />
          Take a photo
        </Button>
        <Button
          type="button"
          variant="outline"
          disabled={disabled || full}
          onClick={() => chooser.current?.click()}
        >
          <Paperclip aria-hidden />
          Choose files
        </Button>
      </div>
      {/* Opens the camera on a phone. A computer shows its file chooser instead. */}
      <input
        ref={camera}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        capture="environment"
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(event) => take(event.currentTarget)}
      />
      <input
        ref={chooser}
        type="file"
        accept={ACCEPT}
        multiple
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        data-testid="choose-files"
        onChange={(event) => take(event.currentTarget)}
      />
      {chosen.length > 0 && (
        <>
          <p role="status" className="text-sm">
            {busy ? `Sending… ${sent} of ${total} sent.` : `${sent} of ${total} sent.`}
          </p>
          <ul className="flex flex-col gap-2">
            {chosen.map((one) => (
              <ChosenFile
                key={one.id}
                chosen={one}
                onRemove={() => uploads.remove(one.id)}
                onRetry={() => uploads.retry(one.id)}
              />
            ))}
          </ul>
        </>
      )}
    </fieldset>
  )
}

const STATUS_TEXT: Record<Chosen['status'], string> = {
  waiting: 'Waits to be sent',
  sending: 'Sending…',
  sent: 'Sent',
  failed: 'Not sent',
  refused: 'Cannot be added',
}

function ChosenFile({
  chosen,
  onRemove,
  onRetry,
}: {
  chosen: Chosen
  onRemove: () => void
  onRetry: () => void
}) {
  const { file, status, progress, error } = chosen
  const wrong = status === 'failed' || status === 'refused'
  return (
    <li
      className={cn(
        'flex min-w-0 flex-wrap items-start gap-3 rounded-lg border bg-card p-3',
        wrong && 'border-destructive/50',
      )}
    >
      <Thumbnail file={file} />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="truncate font-medium" title={file.name}>
          {file.name}
        </p>
        <p className={cn('text-sm', wrong ? 'text-destructive' : 'text-muted-foreground')}>
          {STATUS_TEXT[status]} · {size(file.size)}
          {error && <span className="block">{error}</span>}
        </p>
        {status === 'sending' && (
          <progress
            className="h-2 w-full accent-primary"
            max={1}
            value={progress}
            aria-label={`Sending ${file.name}`}
          />
        )}
      </div>
      {/* Below the name on a phone, so a long name stays readable. */}
      <div className="flex w-full justify-end gap-1 sm:w-auto sm:shrink-0">
        {status === 'failed' && chosen.retry && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label={`Try again to send ${file.name}`}
            onClick={onRetry}
          >
            <RotateCw aria-hidden />
            Try again
          </Button>
        )}
        {status !== 'sending' && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-label={`Remove ${file.name}`}
            onClick={onRemove}
          >
            <X aria-hidden />
            Remove
          </Button>
        )}
      </div>
    </li>
  )
}

/** A small picture of a chosen photo, made on the device. Nothing is shown of a PDF. */
function Thumbnail({ file }: { file: File }) {
  if (!file.type.startsWith('image/')) {
    return (
      <span className="flex size-12 shrink-0 items-center justify-center rounded-md bg-muted">
        <FileText aria-hidden className="size-6 text-muted-foreground" />
      </span>
    )
  }
  return (
    <BlobImage
      content={file}
      alt={`Chosen photo ${file.name}`}
      className="size-12 shrink-0 rounded-md object-cover"
    />
  )
}
