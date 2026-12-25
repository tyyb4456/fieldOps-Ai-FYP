import type { Ref } from 'react'
import { Link } from 'react-router'
import { Field } from '@/components/forms/field'
import { FormError } from '@/components/forms/form-error'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { ApiError } from '@/lib/api/errors'
import { knowledgePath } from './paths'
import type { useChosenFile } from './use-chosen-file'

interface FileFieldProps {
  chosen: ReturnType<typeof useChosenFile>
  inputRef: Ref<HTMLInputElement>
  onChange: () => void
}

export function FileField({ chosen, inputRef, onChange }: FileFieldProps) {
  return (
    <Field
      label="PDF file"
      hint="Up to 50 MB and 500 pages, without a password, and with text that can be selected."
      error={chosen.error}
    >
      {(control) => (
        <Input
          {...control}
          ref={inputRef}
          type="file"
          accept=".pdf,application/pdf"
          className="py-2 file:mr-3 md:py-1"
          onChange={({ target }) => {
            chosen.choose(target.files?.[0] ?? null)
            onChange()
          }}
        />
      )}
    </Field>
  )
}

interface SendProps {
  failure: ApiError | null
  message: string | null
  isPending: boolean
  progress: number
}

/** The error, the button, and how much has left. */
export function Send({ failure, message, isPending, progress }: SendProps) {
  const same = failure?.code === 'DUPLICATE_DOCUMENT' && failure.details.document_id
  return (
    <>
      <FormError>
        {message && (
          <>
            {message}
            {same && (
              <>
                {' '}
                <Link
                  to={knowledgePath.document(same)}
                  className="font-medium underline underline-offset-4"
                >
                  Show that document
                </Link>
              </>
            )}
          </>
        )}
      </FormError>
      {isPending && (
        <progress
          aria-label="Uploading the file"
          max={1}
          value={progress}
          className="h-2 w-full accent-primary"
        />
      )}
      <Button type="submit" disabled={isPending}>
        {isPending ? 'Uploading…' : 'Upload and check'}
      </Button>
    </>
  )
}
