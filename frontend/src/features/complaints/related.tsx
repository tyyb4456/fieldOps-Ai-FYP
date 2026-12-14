import { Link } from 'react-router'
import { Section } from '@/components/section'
import { StatusBadge, type StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'

interface RelatedProps {
  related: Schemas['Related']
  pathTo: (complaintId: string) => string
  /** The words of this area. */
  statuses: Record<Schemas['ComplaintStatus'], StatusWords>
}

export function Related({ related, pathTo, statuses }: RelatedProps) {
  const links = [
    ...(related.follow_up_of ? [{ text: 'Follows up', link: related.follow_up_of }] : []),
    ...(related.follow_ups ?? []).map((link) => ({ text: 'Reported again as', link })),
  ]
  if (links.length === 0) return null
  return (
    <Section title="Belongs together">
      <ul className="flex flex-col gap-2">
        {links.map(({ text, link }) => (
          <li key={link.complaint_id} className="flex flex-wrap items-center gap-2">
            {text}
            <Link className="font-medium underline" to={pathTo(link.complaint_id)}>
              {link.display_reference}
            </Link>
            <StatusBadge {...statuses[link.status]} />
          </li>
        ))}
      </ul>
    </Section>
  )
}
