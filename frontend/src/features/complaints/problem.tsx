import { DateOnly, DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { Section } from '@/components/section'
import type { Schemas } from '@/lib/api/client'
import { assetFacts, SEVERITIES, symptomName, symptomValue } from './words'

interface ProblemProps {
  complaint: Schemas['ComplaintInfo']
  /** What only some people may know. */
  more?: Fact[]
}

/** What was reported, as everyone who sees the complaint reads it. Never the priority. */
export function Problem({ complaint, more = [] }: ProblemProps) {
  const { asset, severity } = complaint
  const facts: Fact[] = [
    { label: 'Equipment', value: asset ? <Equipment asset={asset} /> : 'Not on the list' },
    ...(severity ? [{ label: 'How bad is it?', value: SEVERITIES[severity] }] : []),
    ...Object.entries(complaint.symptoms).map(([name, value]) => ({
      label: symptomName(name),
      value: symptomValue(value),
    })),
    { label: 'Customer', value: complaint.account_name },
    {
      label: 'Reported',
      value: (
        <>
          <DateTime at={complaint.created_at} /> by {complaint.reported_by}
        </>
      ),
    },
    ...more,
  ]
  return (
    <Section title="The problem">
      {complaint.content_deleted_at ? (
        <p className="mb-4 text-muted-foreground">
          What was written here, and the photos and files, were deleted on{' '}
          <DateOnly at={complaint.content_deleted_at} />.
        </p>
      ) : (
        <p className="mb-4 wrap-anywhere whitespace-pre-wrap">{complaint.description}</p>
      )}
      <Facts facts={facts} />
    </Section>
  )
}

export const Equipment = ({ asset }: { asset: Schemas['AssetDetails'] }) => (
  <>
    {asset.type_name}
    <span className="block text-sm font-normal text-muted-foreground">{assetFacts(asset)}</span>
  </>
)

export function Notes({ notes }: { notes: Schemas['NoteOut'][] }) {
  if (notes.length === 0) return null
  return (
    <Section title="Added details">
      <ul className="flex flex-col gap-3">
        {notes.map((note) => (
          <li key={note.note_id} className="rounded-lg bg-muted p-4">
            <p className="wrap-anywhere whitespace-pre-wrap">{note.body}</p>
            <p className="mt-1 text-sm text-muted-foreground">
              {note.author_name} · <DateTime at={note.created_at} />
            </p>
          </li>
        ))}
      </ul>
    </Section>
  )
}
