import type { ReactNode } from 'react'
import { Download, FileClock, FileText, FileX, ImageOff } from 'lucide-react'
import { toast } from 'sonner'
import { DateTime } from '@/components/date-time'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { messageOf } from '@/lib/api/errors'
import { BlobImage } from './blob-image'
import { useComplaintFiles, useDownloadFile, useFileContent, type SavedFile } from './queries'
import { altText, BY, size, USED_FOR, whyClosed } from './words'

interface FilesSectionProps {
  complaintId: string
  /** For example the button that adds files. */
  action?: ReactNode
  /** Who is shown as the sender. A customer only sees their own side anyway. */
  showBy?: boolean
  /** Only what came from this side. */
  only?: SavedFile['by']
}

/** The photos and files that this person may see. The backend decides which ones. */
export function FilesSection({ complaintId, action, showBy = true, only }: FilesSectionProps) {
  const files = useComplaintFiles(complaintId)
  const from = (items: SavedFile[]) => items.filter(({ by }) => !only || by === only)
  return (
    <Section title="Photos and files" action={action}>
      <QueryState
        query={files}
        loading={<Skeleton className="h-24 w-full" />}
        isEmpty={(items) => from(items).length === 0}
        empty={<p className="text-muted-foreground">No photos or files yet.</p>}
      >
        {(items) => <FileCards files={from(items)} showBy={showBy} />}
      </QueryState>
    </Section>
  )
}

export function FileCards({ files, showBy }: { files: SavedFile[]; showBy: boolean }) {
  return (
    <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 print:grid-cols-2">
      {files.map((file) => (
        <FileCard key={file.id} file={file} showBy={showBy} />
      ))}
    </ul>
  )
}

function FileCard({ file, showBy }: { file: SavedFile; showBy: boolean }) {
  const download = useDownloadFile(file)
  const closed = whyClosed(file)
  const Icon = { checking: FileClock, available: FileText, refused: FileX }[file.state]
  const save = () =>
    download.mutate(undefined, { onError: (error) => void toast.error(messageOf(error)) })
  return (
    <li className="flex min-w-0 break-inside-avoid flex-col overflow-hidden rounded-lg border bg-card">
      {file.has_preview && !closed ? (
        <FilePreview file={file} />
      ) : (
        <div className="flex h-40 items-center justify-center bg-muted">
          <Icon aria-hidden className="size-10 text-muted-foreground" />
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-1 p-3">
        <p className="truncate font-medium" title={file.file_name}>
          {file.file_name}
        </p>
        {file.description && (
          <p className="text-sm wrap-anywhere whitespace-pre-wrap">{file.description}</p>
        )}
        <p className="text-sm text-muted-foreground">
          {[showBy && BY[file.by], file.used_for && USED_FOR[file.used_for], size(file.size_bytes)]
            .filter(Boolean)
            .join(' · ')}
          <span className="block">
            <DateTime at={file.created_at} />
          </span>
        </p>
        {closed ? (
          <p className="mt-2 text-sm font-medium">{closed}</p>
        ) : (
          <Button
            type="button"
            variant="outline"
            className="mt-2 self-start print:hidden"
            disabled={download.isPending}
            aria-label={`Save ${file.file_name}`}
            onClick={save}
          >
            <Download aria-hidden />
            {download.isPending ? 'Saving…' : 'Save'}
          </Button>
        )}
      </div>
    </li>
  )
}

/** A small copy without any location, made by the server. */
export function FilePreview({ file }: { file: SavedFile }) {
  const content = useFileContent(file.id, { preview: true })
  if (content.error) {
    return (
      <div className="flex h-40 flex-col items-center justify-center gap-1 bg-muted text-sm text-muted-foreground">
        <ImageOff aria-hidden className="size-8" />
        The photo could not be loaded.
      </div>
    )
  }
  if (!content.data) return <Skeleton className="h-40 w-full rounded-none" />
  return (
    <BlobImage
      content={content.data}
      alt={altText(file)}
      className="h-40 w-full bg-muted object-contain"
    />
  )
}
