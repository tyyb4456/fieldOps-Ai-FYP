import { useState } from 'react'
import { ConfirmDialog } from '@/components/forms/confirm-dialog'
import { FilterSelect } from '@/components/filter-select'
import { LoadMore } from '@/components/load-more'
import { Page } from '@/components/layout/page'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { InvitationDialog, type ChosenStep } from '@/features/admin/setup/invitation-access'
import { InvitationList } from '@/features/admin/setup/invitation-list'
import { tellInvited } from '@/features/admin/setup/invited'
import { MAX_INVITED_TOGETHER } from '@/features/admin/setup/limits'
import { setupPath } from '@/features/admin/setup/paths'
import { useInvitations, useInvite, type Invitation } from '@/features/admin/setup/queries'
import { ALL, INVITATION_GROUPS } from '@/features/admin/setup/words'
import { ROLE_NAMES } from '@/features/identity/roles'
import type { Role } from '@/features/identity/use-me'
import { oneOf, useFilters } from '@/lib/use-filters'

const ROLES = Object.keys(ROLE_NAMES) as Role[]

/** Everybody who was added: who can sign in, and who still needs an email. */
export function Invitations() {
  const [parameters, filter] = useFilters()
  const text = parameters.get('q') ?? ''
  const role = oneOf(parameters.get('role'), ROLES)
  const group =
    INVITATION_GROUPS.find(({ value }) => value === parameters.get('status')) ??
    INVITATION_GROUPS[0]!
  const query = useInvitations({
    q: text || undefined,
    role,
    status: group.states && [...group.states],
  })

  return (
    <Page title="Invitations" back={{ to: setupPath.home, label: 'Setup' }}>
      <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-3">
        <div className="col-span-2 lg:col-span-1">
          <SearchField
            label="Search by name or email"
            value={text}
            onChange={(q) => filter({ q })}
          />
        </div>
        <FilterSelect
          label="Show"
          value={group.value}
          options={INVITATION_GROUPS.map(({ value, label }) => [value, label] as const)}
          onChange={(status) => filter({ status })}
        />
        <FilterSelect
          label="Role"
          value={role ?? ''}
          options={[ALL, ...ROLES.map((one) => [one, ROLE_NAMES[one]] as const)]}
          onChange={(next) => filter({ role: next })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(people) => people.length === 0}
        empty={
          text || role || group.value ? (
            <EmptyState title="Nobody was found">Try other words or other filters.</EmptyState>
          ) : (
            <EmptyState title="Nobody is waiting">
              Everybody who was added can sign in. New technicians and contact people appear here.
            </EmptyState>
          )
        }
      >
        {(people) => (
          <>
            {/* Other filters, other people: nobody stays marked out of sight. */}
            <People key={parameters.toString()} people={people} />
            <LoadMore query={query} label="Show more people" />
          </>
        )}
      </QueryState>
    </Page>
  )
}

function People({ people }: { people: Invitation[] }) {
  const [wanted, setWanted] = useState<ReadonlySet<string>>(new Set())
  const [chosen, setChosen] = useState<ChosenStep | null>(null)
  const [isInviting, setInviting] = useState(false)

  // A contact person of two customers is here twice, and is invited once.
  const free = new Set(
    people
      .filter(({ allowed_actions }) => allowed_actions.includes('invite'))
      .map(({ user_id }) => user_id),
  )
  const marked = new Set([...wanted].filter((id) => free.has(id)))
  const most = Math.min(free.size, MAX_INVITED_TOGETHER)

  const mark = (id: string, isMarked: boolean) => {
    const next = new Set(marked)
    if (isMarked) next.add(id)
    else next.delete(id)
    setWanted(next)
  }

  return (
    <>
      {free.size > 0 && (
        <div className="sticky top-0 z-10 -mx-1 mb-3 flex flex-wrap items-center justify-between gap-3 bg-background px-1 py-2">
          <p role="status">
            {marked.size > 0 ? `${marked.size} selected` : 'Select the people to invite.'}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              onClick={() =>
                setWanted(marked.size >= most ? new Set() : new Set([...free].slice(0, most)))
              }
            >
              {marked.size >= most ? 'Select nobody' : `Select all ${most}`}
            </Button>
            {marked.size > 0 && <Button onClick={() => setInviting(true)}>Invite selected</Button>}
          </div>
        </div>
      )}
      <InvitationList
        invitations={people}
        marked={marked}
        onMark={free.size > 0 ? mark : undefined}
        onChoose={setChosen}
      />
      {chosen && (
        <InvitationDialog
          chosen={chosen}
          latest={people.find(({ id }) => id === chosen.invitation.id)}
          onClose={() => setChosen(null)}
        />
      )}
      {isInviting && (
        <InviteDialog
          people={people}
          userIds={[...marked]}
          // Somebody whose invitation fails can be marked again, and must not be marked still.
          onDone={() => setWanted(new Set())}
          onClose={() => setInviting(false)}
        />
      )}
    </>
  )
}

interface InviteDialogProps {
  people: Invitation[]
  userIds: string[]
  onDone: () => void
  onClose: () => void
}

function InviteDialog({ people, userIds, onDone, onClose }: InviteDialogProps) {
  // The list is loaded again before the dialog closes, and then nobody is marked any more.
  const [count] = useState(userIds.length)
  const [names] = useState(() => new Map(people.map(({ user_id, name }) => [user_id, name])))
  return (
    <ConfirmDialog
      title={count === 1 ? 'Invite 1 person?' : `Invite ${count} people?`}
      description="Each person gets an email with a link to sign in. A contact person of several customers gets one for each of them."
      submitLabel={count === 1 ? 'Send invitation' : 'Send invitations'}
      allowed={userIds.length > 0}
      action={useInvite()}
      input={() => ({ user_ids: userIds })}
      onDone={({ results }) => {
        tellInvited(results, (id) => names.get(id) ?? 'Somebody')
        onDone()
      }}
      onClose={onClose}
    />
  )
}
