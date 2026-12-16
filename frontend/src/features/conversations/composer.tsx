import { useId, type FormEvent, type KeyboardEvent } from 'react'
import { FormError } from '@/components/forms/form-error'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Textarea } from '@/components/ui/textarea'
import { useHasKeyboard } from '@/lib/use-is-wide'

/** As the API allows it. */
const MAX_MESSAGE = 4000
/** From here on, it says how much room is left. */
const NEARLY = 3500

interface ComposerProps {
  draft: string
  problem: string | null
  isSending: boolean
  /** The backend takes a message now. */
  canSend: boolean
  onWrite: (draft: string) => void
  onSend: () => void
}

/**
 * The person can write on while an answer is coming. While the message is on its way it cannot
 * be changed, so what is shown is what is sent.
 */
export function Composer({ draft, problem, isSending, canSend, onWrite, onSend }: ComposerProps) {
  const id = useId()
  const hasKeyboard = useHasKeyboard()
  // As the backend counts: an emoji is one character.
  const length = [...draft.trim()].length
  const isTooLong = length > MAX_MESSAGE
  const isReady = canSend && !isSending && length > 0 && !isTooLong

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (isReady) onSend()
  }
  const onKeyDown = (event: KeyboardEvent) => {
    // On a phone, Enter makes a new line. While somebody writes Japanese, it ends a word.
    if (event.key !== 'Enter' || event.shiftKey || !hasKeyboard || event.nativeEvent.isComposing) {
      return
    }
    event.preventDefault()
    if (isReady) onSend()
  }

  let hint: string | null = null
  if (isTooLong) {
    hint = `This is too long. Use at most ${MAX_MESSAGE} characters. You have ${length}.`
  } else if (length > NEARLY) {
    hint = `${length} of ${MAX_MESSAGE} characters`
  } else if (hasKeyboard) {
    hint = 'Enter sends the message. Shift + Enter starts a new line.'
  }

  return (
    <form onSubmit={submit} className="mx-auto flex w-full max-w-3xl flex-col gap-2">
      <FormError>{problem}</FormError>
      <div className="flex items-end gap-2">
        <Label htmlFor={id} className="sr-only">
          Your message
        </Label>
        <Textarea
          id={id}
          value={draft}
          readOnly={isSending}
          rows={1}
          placeholder="Write a message"
          aria-invalid={isTooLong || undefined}
          aria-describedby={hint ? `${id}-hint` : undefined}
          onChange={(event) => onWrite(event.target.value)}
          onKeyDown={onKeyDown}
          className="max-h-40 min-h-11 flex-1 resize-none py-2.5"
        />
        {/* Not `disabled`: the button would lose the focus when the message is sent. */}
        <Button
          type="submit"
          aria-disabled={!isReady}
          className="h-11 aria-disabled:cursor-default aria-disabled:opacity-50 md:h-11"
        >
          {isSending ? 'Sending…' : 'Send'}
        </Button>
      </div>
      {hint && (
        <p
          id={`${id}-hint`}
          className={
            isTooLong ? 'text-sm font-medium text-destructive' : 'text-xs text-muted-foreground'
          }
        >
          {hint}
        </p>
      )}
    </form>
  )
}

/** Text that cannot be sent any more. It is still the person's own. */
export function UnsentText({ text }: { text: string }) {
  const id = useId()
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-2">
      <Label htmlFor={id}>Your text was not sent. You can copy it.</Label>
      <Textarea id={id} readOnly value={text} className="max-h-40" />
    </div>
  )
}
