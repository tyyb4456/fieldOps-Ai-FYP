import { useId, type ComponentProps, type ReactNode } from 'react'
import { Label } from '@/components/ui/label'

interface ControlProps {
  id: string
  'aria-describedby': string | undefined
  'aria-invalid': true | undefined
}

interface FieldProps {
  label: string
  hint?: string
  error?: string
  optional?: boolean
  /** Gets what connects the input with its label, hint and error. */
  children: (control: ControlProps) => ReactNode
}

function Messages({ id, hint, error }: { id: string; hint?: string; error?: string }) {
  return (
    <>
      {hint && (
        <p id={`${id}-hint`} className="text-sm text-muted-foreground">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${id}-error`} className="text-sm font-medium text-destructive">
          {error}
        </p>
      )}
    </>
  )
}

const describedBy = (id: string, hint?: string, error?: string) =>
  [error && `${id}-error`, hint && `${id}-hint`].filter(Boolean).join(' ') || undefined

export function Field({ label, hint, error, optional = false, children }: FieldProps) {
  const id = useId()
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>
        {label}
        {optional && <span className="font-normal text-muted-foreground">(optional)</span>}
      </Label>
      {children({
        id,
        'aria-describedby': describedBy(id, hint, error),
        'aria-invalid': error ? true : undefined,
      })}
      <Messages id={id} hint={hint} error={error} />
    </div>
  )
}

interface ChoiceFieldProps {
  label: string
  hint?: string
  error?: string
  optional?: boolean
  children: ReactNode
}

/** A question with a few answers. The children are `Choice`s. */
export function ChoiceField({ label, hint, error, optional, children }: ChoiceFieldProps) {
  const id = useId()
  return (
    <fieldset
      aria-describedby={describedBy(id, hint, error)}
      className="flex min-w-0 flex-col gap-2"
    >
      <legend className="mb-2 text-sm font-medium">
        {label}
        {optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
      </legend>
      {children}
      <Messages id={id} hint={hint} error={error} />
    </fieldset>
  )
}

interface ChoiceProps extends ComponentProps<'input'> {
  title: string
  detail?: string
  /** A drawing of what can be chosen. */
  picture?: ReactNode
}

export function Choice({ title, detail, picture, ...input }: ChoiceProps) {
  return (
    <label className="flex min-h-11 cursor-pointer items-start gap-3 rounded-lg border bg-card px-3 py-2.5 has-checked:border-primary has-checked:bg-accent has-focus-visible:border-ring has-focus-visible:ring-3 has-focus-visible:ring-ring/50">
      <input
        type="radio"
        className="mt-0.5 size-5 shrink-0 accent-primary outline-none"
        {...input}
      />
      {picture && <span className="w-14 shrink-0">{picture}</span>}
      <span className="min-w-0">
        <span className="block font-medium wrap-anywhere">{title}</span>
        {detail && (
          <span className="line-clamp-3 text-sm wrap-anywhere text-muted-foreground">{detail}</span>
        )}
      </span>
    </label>
  )
}
