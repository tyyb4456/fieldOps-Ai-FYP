import { useState } from 'react'
import { FormError } from '@/components/forms/form-error'
import { Latest } from '@/components/forms/latest'
import { useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { Button } from '@/components/ui/button'
import type { LatestValue } from '@/lib/changes'
import { detailsOf, detailsSchema, valuesOf } from './details'
import { DetailsFields } from './details-fields'
import { useChangeDocument, type Document } from './queries'
import { AUDIENCES, DOC_TYPES, equipmentOf, languageName } from './words'

type Details = ReturnType<typeof detailsOf>
type Name = keyof Details

const LABELS: Record<Name, string> = {
  title: 'Title',
  doc_type: 'Kind',
  publisher: 'Publisher',
  language: 'Language',
  audience: 'For',
  equipment: 'Equipment',
}

const NAMES = Object.keys(LABELS) as Name[]

const differ = (one: Details, other: Details) =>
  NAMES.filter((name) => JSON.stringify(one[name]) !== JSON.stringify(other[name]))

/** Only what the person changed, so a value that somebody else changed is not put back. */
const changesOf = (before: Details, now: Details): Partial<Details> =>
  Object.fromEntries(differ(before, now).map((name) => [name, now[name]]))

function shown(document: Document, name: Name): string {
  switch (name) {
    case 'doc_type':
      return DOC_TYPES[document.doc_type]
    case 'language':
      return languageName(document.language)
    case 'audience':
      return AUDIENCES[document.audience]
    case 'equipment':
      return equipmentOf(document).join(', ') || 'All equipment'
    default:
      return document[name] ?? 'empty'
  }
}

export function EditForm({ document, onDone }: { document: Document; onDone: () => void }) {
  const [before] = useState(() => detailsOf(valuesOf(document)))
  const action = useChangeDocument(document.id)
  const { version, hasChanged, onError } = useSeenVersion(document.version)
  const { form, submit, error, isPending } = useActionForm({
    schema: detailsSchema,
    defaultValues: valuesOf(document),
    action,
    input: (values) => ({
      expected_version: version,
      ...changesOf(before, detailsOf(values)),
    }),
    onDone,
    onError,
  })
  const latest: LatestValue[] | undefined = hasChanged
    ? differ(before, detailsOf(valuesOf(document))).map((name) => ({
        label: LABELS[name],
        value: shown(document, name),
      }))
    : undefined

  return (
    <form
      noValidate
      onSubmit={submit}
      className="flex max-w-2xl flex-col items-start gap-6 *:w-full"
    >
      <Latest values={latest} />
      <DetailsFields form={form} />
      <p className="text-sm text-muted-foreground">
        After a new title, kind or model, the text is prepared again. What is published stays as it
        is until that is done. Everything else counts at once.
      </p>
      <FormError>{error}</FormError>
      <Button type="submit" disabled={isPending}>
        {isPending ? 'Saving…' : 'Save'}
      </Button>
    </form>
  )
}
