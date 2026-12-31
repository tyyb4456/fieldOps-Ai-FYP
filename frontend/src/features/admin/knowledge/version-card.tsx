import { useState } from 'react'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { FormError } from '@/components/forms/form-error'
import { TextDialog } from '@/components/forms/text-dialog'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { size } from '@/features/files/words'
import { messageOf } from '@/lib/api/errors'
import { knowledgePath } from './paths'
import {
  isInWork,
  useCheckAgain,
  useDeleteFile,
  usePrepare,
  usePublish,
  useRevoke,
  type DocumentVersion,
} from './queries'
import { problemWords, REFUSALS, stateOf, versionName, WARNINGS } from './words'

interface VersionProps {
  documentId: string
  version: DocumentVersion
  /** The one that is published now, if there is one. */
  published: DocumentVersion | undefined
}

type Dialog = 'publish' | 'revoke' | 'delete_file'

export function VersionCard({ documentId, version, published }: VersionProps) {
  const [open, setOpen] = useState<Dialog | null>(null)
  const { file_name, size_bytes, page_count, uploaded_by, created_at } = version
  const can = (action: DocumentVersion['allowed_actions'][number]) =>
    version.allowed_actions.includes(action)
  const name = versionName(version)
  const hasText =
    page_count !== null &&
    !version.file_deleted &&
    version.status !== 'rejected' &&
    version.status !== 'quarantined'
  const dialog = { documentId, version, onClose: () => setOpen(null) }
  return (
    <li className="flex flex-col items-start gap-3 rounded-2xl border bg-card p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="font-semibold wrap-anywhere">{name}</h3>
        {/* A screen reader says it when a job comes to its end. */}
        <span role="status">
          <StatusBadge {...stateOf(version)} />
        </span>
      </div>
      <Explanation version={version} />
      <Progress version={version} />
      <div className="text-sm text-muted-foreground">
        <p className="wrap-anywhere">
          {[
            file_name,
            size(size_bytes),
            page_count && `${page_count} ${page_count === 1 ? 'page' : 'pages'}`,
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
        <p>
          {uploaded_by}, <DateTime at={created_at} />
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        {can('publish') && (
          <Button aria-label={`Publish ${name}`} onClick={() => setOpen('publish')}>
            Publish
          </Button>
        )}
        {hasText && (
          <Button asChild variant="outline">
            <Link
              to={knowledgePath.text(documentId, version.id)}
              aria-label={`Look at the text of ${name}`}
            >
              Look at the text
            </Link>
          </Button>
        )}
        {can('check_again') && <Again {...dialog} what="check" />}
        {can('prepare') && <Again {...dialog} what="prepare" />}
        {can('revoke') && (
          <Button variant="outline" aria-label={`Revoke ${name}`} onClick={() => setOpen('revoke')}>
            Revoke
          </Button>
        )}
        {can('delete_file') && (
          <Button
            variant="outline"
            aria-label={`Delete the file of ${name}`}
            onClick={() => setOpen('delete_file')}
          >
            Delete the file
          </Button>
        )}
      </div>
      {open === 'publish' && <PublishDialog {...dialog} published={published} />}
      {open === 'revoke' && <RevokeDialog {...dialog} />}
      {open === 'delete_file' && <DeleteFileDialog {...dialog} />}
    </li>
  )
}

function Explanation({ version }: { version: DocumentVersion }) {
  const { status, refusal, operation, is_ready, warnings } = version
  const problem = problemWords(operation)
  if (refusal) return <p>{REFUSALS[refusal]}</p>
  switch (status) {
    case 'revoked':
      return (
        <p className="wrap-anywhere">
          Nobody can find it any more. Reason: {version.revoke_reason}
          {version.file_deleted && ' The file was deleted.'}
        </p>
      )
    case 'published':
      return (
        <>
          <p>
            This version counts. The assistants will find it as soon as they can search documents.
          </p>
          {isInWork(version) && (
            <p>It is being prepared again. Until then, the earlier text counts.</p>
          )}
          {problem && (
            <p>The last preparation did not work, and the earlier text still counts. {problem}</p>
          )}
        </>
      )
    case 'superseded':
      return (
        <p>
          A later choice took its place.{' '}
          {problem ??
            (is_ready
              ? 'It is ready to be published again.'
              : 'To use it again, prepare it first.')}
        </p>
      )
    case 'checked':
      if (problem) return <p>{problem}</p>
      if (isInWork(version)) {
        return (
          <p>The file is good. Its text is prepared now. You can leave this page. It goes on.</p>
        )
      }
      if (!is_ready) return <p>The file is good. Prepare it, so that it can be published.</p>
      return (
        <>
          <p>Nobody can find it yet. Look at the text, and then publish it.</p>
          <Warnings of={warnings} />
        </>
      )
    default:
      if (problem) return <p>{problem}</p>
      return (
        <p>Viruses, password, pages and text are checked. You can leave this page. It goes on.</p>
      )
  }
}

const Warnings = ({ of }: { of: DocumentVersion['warnings'] }) =>
  of.length > 0 && (
    <ul aria-label="Warnings" className="list-disc pl-5">
      {of.map((warning) => (
        <li key={warning}>{WARNINGS[warning]}</li>
      ))}
    </ul>
  )

function Progress({ version }: { version: DocumentVersion }) {
  const { stage, done, total } = version.operation
  if (!isInWork(version) || done === null || !total) return null
  const isReading = stage === 'extracting'
  return (
    <div className="w-full max-w-md text-sm">
      <progress
        aria-label={isReading ? 'Reading the pages' : 'Preparing the text for the search'}
        max={total}
        value={done}
        className="h-2 w-full accent-primary"
      />
      <p className="tabular-nums">
        {isReading
          ? `Step 1 of 2: ${done} of ${total} pages were read`
          : `Step 2 of 2: ${done} of ${total} pieces of text are ready`}
      </p>
    </div>
  )
}

interface PartProps {
  documentId: string
  version: DocumentVersion
  onClose: () => void
}

function Again({ documentId, version, what }: PartProps & { what: 'check' | 'prepare' }) {
  const ids = { documentId, versionId: version.id }
  const check = useCheckAgain(ids)
  const prepare = usePrepare(ids)
  const action = what === 'check' ? check : prepare
  const words =
    what === 'check'
      ? 'Check again'
      : version.operation.type === 'document_check'
        ? 'Prepare'
        : 'Prepare again'
  return (
    <>
      <Button
        variant="outline"
        aria-label={`${words}: ${versionName(version)}`}
        disabled={action.isPending}
        onClick={() => action.mutate()}
      >
        {words}
      </Button>
      <FormError>{action.error && messageOf(action.error)}</FormError>
    </>
  )
}

function PublishDialog({
  documentId,
  version,
  published,
  onClose,
}: PartProps & Pick<VersionProps, 'published'>) {
  const action = usePublish({ documentId, versionId: version.id })
  const name = versionName(version)
  const hasWarnings = version.warnings.length > 0
  return (
    <ConfirmDialog
      title={`Publish ${name}?`}
      description={
        <span className="flex flex-col gap-2">
          <span>
            It counts from this moment.
            {published && ` ${versionName(published)} will not be found any more.`}
          </span>
          {version.warnings.map((warning) => (
            <span key={warning}>{WARNINGS[warning]}</span>
          ))}
          {hasWarnings && <span>Publish it only if you have looked at the text.</span>}
        </span>
      }
      submitLabel={hasWarnings ? 'Publish anyway' : 'Publish'}
      allowed={version.allowed_actions.includes('publish')}
      action={action}
      input={() => ({ accept_warnings: hasWarnings })}
      onDone={() => void toast.success(`${name} is published.`)}
      onClose={onClose}
    />
  )
}

function RevokeDialog({ documentId, version, onClose }: PartProps) {
  const action = useRevoke({ documentId, versionId: version.id })
  const name = versionName(version)
  return (
    <TextDialog
      words={{
        title: `Revoke ${name}?`,
        description:
          'Nobody finds it any more, at once and for good. No other version takes its place. The file stays until somebody deletes it.',
        label: 'Why?',
        hint: 'Other admins see this.',
        missing: 'Say why it is revoked.',
        submitLabel: 'Revoke',
        destructive: true,
      }}
      max={500}
      allowed={version.allowed_actions.includes('revoke')}
      action={action}
      input={(reason) => ({ reason })}
      onDone={() => void toast.success(`${name} is revoked.`)}
      onClose={onClose}
    />
  )
}

function DeleteFileDialog({ documentId, version, onClose }: PartProps) {
  const action = useDeleteFile({ documentId, versionId: version.id })
  return (
    <ConfirmDialog
      title={`Delete the file of ${versionName(version)}?`}
      description="The file and its text are deleted, and nobody can bring them back. The version stays in this list."
      submitLabel="Delete the file"
      destructive
      allowed={version.allowed_actions.includes('delete_file')}
      action={action}
      input={() => undefined}
      onDone={() => void toast.success('The file was deleted.')}
      onClose={onClose}
    />
  )
}
