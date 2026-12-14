import { useRef, useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router'
import { DateTime } from '@/components/date-time'
import { FilterSelect } from '@/components/filter-select'
import { Field } from '@/components/forms/field'
import { FormError } from '@/components/forms/form-error'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { RecordList } from '@/components/record-list'
import { Section } from '@/components/section'
import { EmptyState, QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { DownloadButton } from '@/features/admin/setup/download-button'
import {
  useImports,
  useTemplate,
  useUpload,
  type ImportType,
} from '@/features/admin/setup/import-queries'
import {
  IMPORT_STATUS,
  IMPORT_TYPES,
  importType,
  missingFirst,
  rowsOf,
} from '@/features/admin/setup/import-words'
import { setupPath } from '@/features/admin/setup/paths'
import { useMayEdit, useSetupStatus } from '@/features/admin/setup/queries'
import { messageOf } from '@/lib/api/errors'
import { oneOf, useFilters } from '@/lib/use-filters'

const TYPES = IMPORT_TYPES.map(({ type }) => type)

/** From an empty template to an uploaded file. What it would change is on the page of the import. */
export function Imports() {
  const mayEdit = useMayEdit()
  const [parameters, change] = useFilters()
  const type = oneOf(parameters.get('type'), TYPES) ?? 'skills'

  return (
    <Page title="Import" back={{ to: setupPath.home, label: 'Setup' }}>
      <div className="flex flex-col gap-10">
        {mayEdit && (
          <Section title="Upload a file">
            <div className="flex max-w-2xl flex-col gap-6">
              <p className="text-muted-foreground">
                There is one file for each kind of data. Import them in the order of the list,
                because later files name records of earlier ones. First you see what a file would
                change. Nothing is saved before you apply it.
              </p>
              <FilterSelect
                label="What do you want to import?"
                value={type}
                options={IMPORT_TYPES.map((one, at) => [one.type, `${at + 1}. ${one.label}`])}
                onChange={(next) => change({ type: next })}
              />
              <Preparation key={type} type={type} />
              <Upload type={type} />
            </div>
          </Section>
        )}
        <Section title="Imports so far">
          <Earlier />
        </Section>
      </div>
    </Page>
  )
}

function Preparation({ type }: { type: ImportType }) {
  const { data } = useSetupStatus()
  const missing = missingFirst(type, data?.counts)
  return (
    <div className="flex flex-col items-start gap-4">
      {missing.length > 0 && (
        <p role="status" className="w-full rounded-lg bg-muted px-4 py-3">
          There are no {missing.join(' and no ')} yet. Import them first. Otherwise every row that
          names one of them gets an error.
        </p>
      )}
      <ul className="flex list-disc flex-col gap-1 pl-5">
        {importType(type).hints.map((hint) => (
          <li key={hint}>{hint}</li>
        ))}
        <li>Delete the example row. An empty cell leaves what is already saved as it is.</li>
        <li>In Excel, save the file as “CSV UTF-8 (Comma delimited)”.</li>
      </ul>
      <DownloadButton label="Download template" download={useTemplate(type)} />
    </div>
  )
}

function Upload({ type }: { type: ImportType }) {
  const navigate = useNavigate()
  const upload = useUpload()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [isMissing, setMissing] = useState(false)

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!file) {
      setMissing(true)
      input.current?.focus()
      return
    }
    upload.mutate(
      { type, file },
      { onSuccess: ({ import_id }) => void navigate(setupPath.import(import_id)) },
    )
  }

  return (
    <form noValidate onSubmit={submit} className="flex flex-col items-start gap-4">
      <div className="w-full">
        <Field
          label="Your CSV file"
          hint="Up to 5 MB and 5,000 rows."
          error={isMissing ? 'Choose a file first.' : undefined}
        >
          {(control) => (
            <Input
              {...control}
              ref={input}
              type="file"
              accept=".csv,text/csv"
              className="py-2 file:mr-3 md:py-1"
              onChange={({ target }) => {
                setFile(target.files?.[0] ?? null)
                setMissing(false)
                upload.reset()
              }}
            />
          )}
        </Field>
      </div>
      <FormError>{upload.error && messageOf(upload.error)}</FormError>
      <Button type="submit" disabled={upload.isPending}>
        {upload.isPending ? 'Uploading…' : 'Upload and check'}
      </Button>
    </form>
  )
}

function Earlier() {
  const query = useImports()
  return (
    <QueryState
      query={query}
      isEmpty={(imports) => imports.length === 0}
      empty={<EmptyState title="Nothing was imported yet" />}
    >
      {(imports) => (
        <>
          <RecordList
            label="Imports"
            items={imports}
            keyOf={({ id }) => id}
            linkTitle="File"
            link={({ id, file_name }) => ({ to: setupPath.import(id), text: file_name })}
            columns={[
              { title: 'Data', cell: ({ type }) => importType(type).label },
              { title: 'Status', cell: ({ status }) => <StatusBadge {...IMPORT_STATUS[status]} /> },
              { title: 'Size', cell: ({ counts }) => rowsOf(counts.total) },
              { title: 'Uploaded by', cell: ({ created_by }) => created_by },
              { title: 'Uploaded', cell: ({ created_at }) => <DateTime at={created_at} /> },
            ]}
            card={({ type, status, counts, created_by, created_at }) => (
              <div className="mt-2 flex flex-col items-start gap-2 text-sm">
                <StatusBadge {...IMPORT_STATUS[status]} />
                <p>
                  {importType(type).label}, {rowsOf(counts.total)}
                </p>
                <p className="text-muted-foreground">
                  {created_by}, <DateTime at={created_at} />
                </p>
              </div>
            )}
          />
          <LoadMore query={query} label="Show more imports" />
        </>
      )}
    </QueryState>
  )
}
