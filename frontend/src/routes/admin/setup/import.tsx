import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link, useParams } from 'react-router'
import { Attention } from '@/components/attention'
import { DateTime } from '@/components/date-time'
import { Facts } from '@/components/facts'
import { FilterSelect } from '@/components/filter-select'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { EmptyState, QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { DownloadButton } from '@/features/admin/setup/download-button'
import {
  isWorking,
  useCancelImport,
  useCommitImport,
  useErrorsFile,
  useImport,
  useImportRows,
  type Import as Job,
  type ImportRow,
  type RowAction,
} from '@/features/admin/setup/import-queries'
import {
  changesOf,
  formatCount,
  IMPORT_PROBLEMS,
  importType,
  nextType,
  ROW_ACTIONS,
  ROW_FILTERS,
  rowsOf,
} from '@/features/admin/setup/import-words'
import { setupPath } from '@/features/admin/setup/paths'

/** One uploaded file: the check, what it would change, and the result. */
export function Import() {
  const { importId = '' } = useParams()
  const query = useImport(importId)
  useFreshSetupAfter(query.data)
  const title = query.data ? `Import: ${importType(query.data.type).label}` : 'Import'

  return (
    <Page title={title} back={{ to: setupPath.imports, label: 'Import' }}>
      <QueryState query={query}>{(job) => <Details job={job} />}</QueryState>
    </Page>
  )
}

/** When a worker has applied the file, the lists that were loaded before are old. */
function useFreshSetupAfter(job: Job | undefined) {
  const queries = useQueryClient()
  const before = useRef(job?.status)
  const status = job?.status
  useEffect(() => {
    if (before.current === 'committing' && status !== 'committing') {
      void queries.invalidateQueries()
    }
    before.current = status
  }, [queries, status])
}

type Step = 'commit' | 'cancel'

function Details({ job }: { job: Job }) {
  const [step, setStep] = useState<Step | null>(null)
  const { allowed_actions: allowed, counts } = job
  const may = (action: (typeof allowed)[number]) => allowed.includes(action)
  const changes = changesOf(job)

  return (
    <div className="flex flex-col gap-8">
      <State job={job}>
        <div className="flex flex-wrap gap-2 empty:hidden">
          {may('commit') && (
            <Button onClick={() => setStep('commit')}>Apply {rowsOf(changes)}</Button>
          )}
          {may('cancel') && (
            <Button variant="outline" onClick={() => setStep('cancel')}>
              Cancel import
            </Button>
          )}
        </div>
      </State>

      {!isWorking(job) && job.status !== 'cancelled' && (
        <Section title="Rows">
          <div className="flex flex-col gap-4">
            <Counts job={job} />
            {may('download_errors') && <ErrorsFile job={job} />}
            {job.has_rows ? (
              <Rows job={job} />
            ) : (
              <p className="text-muted-foreground">
                The file and its rows were deleted after some time. The numbers stay.
              </p>
            )}
          </div>
        </Section>
      )}

      <Section title="File">
        <Facts
          facts={[
            { label: 'Name', value: job.file_name },
            { label: 'Size', value: rowsOf(counts.total) },
            { label: 'Uploaded by', value: job.created_by },
            { label: 'Uploaded', value: <DateTime at={job.created_at} /> },
          ]}
        />
      </Section>

      {step === 'commit' && <CommitDialog job={job} onClose={() => setStep(null)} />}
      {step === 'cancel' && <CancelDialog job={job} onClose={() => setStep(null)} />}
    </div>
  )
}

/** What happens now, and what the person can do. */
function State({ job, children }: { job: Job; children: ReactNode }) {
  const { status, counts, expires_at, allowed_actions } = job
  const { label, path, type } = importType(job.type)
  const changes = changesOf(job)

  switch (status) {
    case 'uploaded':
    case 'validating':
      return (
        <Working
          title="The file is being checked"
          done={counts.create + counts.update + counts.unchanged + counts.error}
          total={counts.total}
        >
          {children}
        </Working>
      )
    case 'committing':
      return (
        <Working title="The changes are being applied" done={counts.applied} total={changes}>
          <p className="text-muted-foreground">You can leave this page. It goes on.</p>
        </Working>
      )
    case 'validated':
      if (!allowed_actions.includes('commit')) {
        return (
          <Box title="There is nothing to apply">
            <p>
              {counts.error > 0
                ? 'No row without errors would change anything. Correct the file and upload it again.'
                : 'Everything in this file is saved like this already.'}
            </p>
            {children}
          </Box>
        )
      }
      return (
        <Attention title="Look at the changes and apply them">
          <p>
            Nothing is saved yet.
            {counts.error > 0 && ` ${rowsOf(counts.error)} with errors will be left out.`}
            {expires_at && (
              <>
                {' '}
                You can apply it until <DateTime at={expires_at} />.
              </>
            )}
          </p>
          {children}
        </Attention>
      )
    case 'completed':
    case 'completed_with_errors': {
      const next = nextType(type)
      return (
        <Box title={`${rowsOf(counts.applied)} applied`} isGood={status === 'completed'}>
          {counts.error > 0 && (
            <p>
              {counts.error === 1
                ? '1 row with errors was left out. Download it, correct it, and upload that file.'
                : `${rowsOf(counts.error)} with errors were left out. Download them, correct them, and upload that file.`}
            </p>
          )}
          {(type === 'technicians' || type === 'contacts') && (
            <p>
              Nobody got an email. Invite the new people on the page{' '}
              <TextLink to={setupPath.invitations}>Invitations</TextLink>.
            </p>
          )}
          <p className="flex flex-wrap gap-x-6">
            <TextLink to={path}>Show {label.toLowerCase()}</TextLink>
            {next && (
              <TextLink to={`${setupPath.imports}?type=${next.type}`}>
                Next: {next.label.toLowerCase()}
              </TextLink>
            )}
          </p>
        </Box>
      )
    }
    case 'failed':
      return (
        <Box title="The import failed">
          <p>{job.problem && IMPORT_PROBLEMS[job.problem]}</p>
          {counts.applied > 0 && (
            <p>
              {rowsOf(counts.applied)} {counts.applied === 1 ? 'was' : 'were'} applied before. If
              you upload the file again, only the others change something.
            </p>
          )}
          <UploadAgain job={job} />
        </Box>
      )
    case 'cancelled':
    case 'expired':
      return (
        <Box title={status === 'expired' ? 'Nobody applied it in time' : 'It was cancelled'}>
          <p>Nothing was saved.</p>
          <UploadAgain job={job} />
        </Box>
      )
  }
}

const UploadAgain = ({ job }: { job: Job }) => (
  <TextLink to={`${setupPath.imports}?type=${job.type}`}>Upload a file</TextLink>
)

const TextLink = ({ to, children }: { to: string; children: ReactNode }) => (
  <Link
    to={to}
    className="inline-flex min-h-11 items-center rounded-md font-medium underline underline-offset-4 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-0"
  >
    {children}
  </Link>
)

interface BoxProps {
  title: string
  isGood?: boolean
  children: ReactNode
}

function Box({ title, isGood = false, children }: BoxProps) {
  return (
    <section
      aria-label={title}
      className={`flex flex-col items-start gap-3 rounded-lg p-4 ${isGood ? 'bg-success text-success-foreground' : 'bg-muted'}`}
    >
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  )
}

interface WorkingProps {
  title: string
  done: number
  total: number
  children: ReactNode
}

function Working({ title, done, total, children }: WorkingProps) {
  return (
    <Box title={title}>
      <progress aria-label={title} value={done} max={total} className="h-2 w-full accent-primary" />
      <p className="tabular-nums">
        {formatCount(done)} of {rowsOf(total)}
      </p>
      {children}
    </Box>
  )
}

function Counts({ job }: { job: Job }) {
  const { counts } = job
  const numbers = [
    { ...ROW_ACTIONS.create, count: counts.create },
    { ...ROW_ACTIONS.update, count: counts.update },
    { ...ROW_ACTIONS.unchanged, count: counts.unchanged },
    { label: 'With errors', count: counts.error },
  ]
  return (
    <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {numbers.map(({ label, count }) => (
        <div key={label} className="flex flex-col-reverse rounded-2xl border bg-card p-4">
          <dt>{label}</dt>
          <dd className="text-3xl font-semibold tabular-nums">{formatCount(count)}</dd>
        </div>
      ))}
    </dl>
  )
}

const ErrorsFile = ({ job }: { job: Job }) => (
  <DownloadButton label="Download the rows with errors" download={useErrorsFile(job)} />
)

/** Errors first, because they are what an admin can do something about. */
function Rows({ job }: { job: Job }) {
  const [shown, setShown] = useState<RowAction | ''>(job.counts.error > 0 ? 'error' : '')
  const query = useImportRows(job, shown || undefined)
  return (
    <div className="flex flex-col gap-4">
      <div className="max-w-xs">
        <FilterSelect
          label="Show"
          value={shown}
          options={ROW_FILTERS}
          onChange={(value) => setShown(value as RowAction | '')}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(rows) => rows.length === 0}
        empty={<EmptyState title="There are no such rows" />}
      >
        {(rows) => (
          <>
            <ul aria-label="Rows of the file" className="divide-y rounded-2xl border bg-card">
              {rows.map((row) => (
                <Row key={row.id} row={row} />
              ))}
            </ul>
            <LoadMore query={query} label="Show more rows" />
          </>
        )}
      </QueryState>
    </div>
  )
}

function Row({ row }: { row: ImportRow }) {
  const problems = [...row.errors, ...row.warnings]
  return (
    <li className="px-4 py-3">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="text-sm text-muted-foreground tabular-nums">Row {row.number}</span>
        <span className="font-medium wrap-anywhere">{row.key || 'No reference'}</span>
        <StatusBadge {...ROW_ACTIONS[row.action]} />
      </p>
      {problems.length > 0 && (
        <ul className="mt-1 text-sm wrap-anywhere">
          {problems.map(({ code, column, message }) => (
            <li key={`${code} ${column} ${message}`}>
              {column && <code className="font-medium">{column}: </code>}
              {message}
            </li>
          ))}
        </ul>
      )}
    </li>
  )
}

interface DialogProps {
  job: Job
  onClose: () => void
}

function CommitDialog({ job, onClose }: DialogProps) {
  // The answer is loaded before the dialog closes, and then there is nothing left to apply.
  const [count] = useState(changesOf(job))
  return (
    <ConfirmDialog
      title={`Apply ${rowsOf(count)}?`}
      description="This changes your data now. It cannot be undone in one step, and it cannot be stopped once it has started. No invitations are sent."
      submitLabel="Apply"
      allowed={job.allowed_actions.includes('commit')}
      action={useCommitImport(job.id)}
      input={() => ({ expected_version: job.version })}
      onDone={() => {}}
      onClose={onClose}
    />
  )
}

function CancelDialog({ job, onClose }: DialogProps) {
  return (
    <ConfirmDialog
      title="Cancel this import?"
      description="Nothing was saved yet, and nothing will be. You can upload the file again later."
      submitLabel="Cancel import"
      destructive
      allowed={job.allowed_actions.includes('cancel')}
      action={useCancelImport(job.id)}
      input={() => undefined}
      onDone={() => {}}
      onClose={onClose}
    />
  )
}
