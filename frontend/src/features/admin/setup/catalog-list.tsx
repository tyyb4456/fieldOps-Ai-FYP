import { useState } from 'react'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { SkillNeedsDialog } from '@/features/admin/skill-needs'
import { ChangeEntryDialog, SwitchEntryDialog } from './catalog-dialogs'
import {
  useLatestEntry,
  useMayEdit,
  useSetEntrySkills,
  type CatalogEntry,
  type CatalogKind,
} from './queries'
import { tellSaved } from './saved'
import { describeNeeds, inUse } from './words'

interface CatalogListProps {
  kind: CatalogKind
  label: string
  entries: CatalogEntry[]
}

type Open = { what: 'change' | 'switch' | 'skills'; entry: CatalogEntry } | null

export function CatalogList({ kind, label, entries }: CatalogListProps) {
  const mayEdit = useMayEdit()
  // With the entry as it was: after a change, the list can be without it.
  const [open, setOpen] = useState<Open>(null)
  const dialog = open && { kind, entry: open.entry, onClose: () => setOpen(null) }
  return (
    <>
      <ul aria-label={label} className="divide-y rounded-2xl border bg-card">
        {entries.map((entry) => (
          <li
            key={entry.id}
            className="flex flex-col gap-3 p-4 lg:flex-row lg:items-center lg:justify-between"
          >
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-medium wrap-anywhere">{entry.name}</span>
                <span className="text-sm wrap-anywhere text-muted-foreground">{entry.code}</span>
                {!entry.active && <StatusBadge {...inUse(false)} />}
              </p>
              {entry.description && (
                <p className="mt-1 text-sm wrap-anywhere text-muted-foreground">
                  {entry.description}
                </p>
              )}
              {entry.skills && <Needs skills={entry.skills} />}
            </div>
            {mayEdit && (
              <div className="flex shrink-0 flex-wrap gap-2">
                {entry.skills && (
                  <Button
                    variant="outline"
                    aria-label={`Skills of ${entry.name}`}
                    onClick={() => setOpen({ what: 'skills', entry })}
                  >
                    Skills
                  </Button>
                )}
                <Button
                  variant="outline"
                  aria-label={`Change ${entry.name}`}
                  onClick={() => setOpen({ what: 'change', entry })}
                >
                  Change
                </Button>
                <Button
                  variant="outline"
                  aria-label={`Switch ${entry.active ? 'off' : 'on'} ${entry.name}`}
                  onClick={() => setOpen({ what: 'switch', entry })}
                >
                  Switch {entry.active ? 'off' : 'on'}
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {dialog && open.what === 'change' && <ChangeEntryDialog {...dialog} />}
      {dialog && open.what === 'switch' && <SwitchEntryDialog {...dialog} />}
      {dialog && open.what === 'skills' && <EntrySkillsDialog {...dialog} />}
    </>
  )
}

function Needs({ skills }: { skills: NonNullable<CatalogEntry['skills']> }) {
  const isOpen = !skills.some(({ requirement }) => requirement === 'required')
  return (
    <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
      {skills.length > 0 && <span className="wrap-anywhere">Needs {describeNeeds(skills)}</span>}
      {isOpen && <Badge variant="outline">No required skill</Badge>}
    </div>
  )
}

interface EntrySkillsDialogProps {
  entry: CatalogEntry
  onClose: () => void
}

function EntrySkillsDialog({ entry, onClose }: EntrySkillsDialogProps) {
  const seen = useSeenVersion(entry.version)
  const latest = useLatestEntry('asset-types', entry, seen.hasChanged)
  return (
    <SkillNeedsDialog
      title={`Skills for ${entry.name}`}
      description="A technician needs every required skill to get a job on this equipment. Jobs that exist already keep their own list."
      needs={entry.skills ?? []}
      latest={latest?.skills}
      seen={seen}
      action={useSetEntrySkills(entry.id)}
      onDone={(result) => tellSaved(result, 'The skills were saved.')}
      onClose={onClose}
    />
  )
}
