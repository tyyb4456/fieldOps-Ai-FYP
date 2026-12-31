import { CircleCheck } from 'lucide-react'
import { Link } from 'react-router'
import { Attention } from '@/components/attention'
import { Page } from '@/components/layout/page'
import { Section } from '@/components/section'
import { QueryState } from '@/components/states'
import { setupPath } from '@/features/admin/setup/paths'
import { useMayEdit, useSetupStatus } from '@/features/admin/setup/queries'
import { issuePath, issueTitle } from '@/features/admin/setup/words'
import type { Schemas } from '@/lib/api/client'

type Status = Schemas['SetupStatusOut']
type Issue = Schemas['SetupIssueOut']

const FOCUS = 'outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

export function SetupHome() {
  const query = useSetupStatus()
  const mayEdit = useMayEdit()
  return (
    <Page title="Setup">
      <QueryState query={query}>
        {({ ready_for_assignments, issues, counts }) => {
          const blockers = issues.filter(({ severity }) => severity === 'blocker')
          const warnings = issues.filter(({ severity }) => severity === 'warning')
          return (
            <div className="flex flex-col gap-10">
              {ready_for_assignments ? <Ready /> : <NotReady blockers={blockers} />}
              {warnings.length > 0 && (
                <Section title="Worth a look">
                  <ul className="divide-y rounded-2xl border bg-card">
                    {warnings.map((issue) => (
                      <li key={issue.code} className="px-4 py-3">
                        <IssueLink issue={issue} />
                        <p className="text-sm text-muted-foreground">{issue.hint}</p>
                      </li>
                    ))}
                  </ul>
                </Section>
              )}
              <Section title="Your data">
                <Counts counts={counts} />
              </Section>
              {mayEdit && (
                <Section title="Many records at once">
                  <Link
                    to={setupPath.imports}
                    className={`flex flex-col rounded-2xl border bg-card p-4 hover:border-primary/50 ${FOCUS}`}
                  >
                    <span className="font-medium">Import</span>
                    <span className="text-sm text-muted-foreground">
                      Fill in a spreadsheet, check what it would change, and apply it.
                    </span>
                  </Link>
                </Section>
              )}
              <Section title="Sign-in">
                <Link
                  to={setupPath.invitations}
                  className={`flex flex-col rounded-2xl border bg-card p-4 hover:border-primary/50 ${FOCUS}`}
                >
                  <span className="font-medium">Invitations</span>
                  <span className="text-sm text-muted-foreground">
                    Who can sign in, and who still needs an email.
                  </span>
                </Link>
              </Section>
              <Section title="Notifications">
                <Link
                  to={setupPath.emails}
                  className={`flex flex-col rounded-2xl border bg-card p-4 hover:border-primary/50 ${FOCUS}`}
                >
                  <span className="font-medium">Failed emails</span>
                  <span className="text-sm text-muted-foreground">
                    What could not be sent. In the app, everybody sees it anyway.
                  </span>
                </Link>
              </Section>
            </div>
          )
        }}
      </QueryState>
    </Page>
  )
}

function Ready() {
  return (
    <section
      aria-label="Ready for assignments"
      className="flex items-start gap-3 rounded-lg bg-success p-4 text-success-foreground"
    >
      <CircleCheck aria-hidden className="mt-0.5 size-5 shrink-0" />
      <div>
        <h2 className="text-lg font-semibold">Ready for assignments</h2>
        <p>At least one technician can take a job on your equipment.</p>
      </div>
    </section>
  )
}

function NotReady({ blockers }: { blockers: Issue[] }) {
  return (
    <Attention title="Not ready for assignments">
      <p>Nobody can take a job before this is done:</p>
      <ul className="flex flex-col gap-3">
        {blockers.map((issue) => (
          <li key={issue.code}>
            <IssueLink issue={issue} />
            <p className="text-sm">{issue.hint}</p>
          </li>
        ))}
      </ul>
    </Attention>
  )
}

/** Opens the list with the records that it counts. */
function IssueLink({ issue }: { issue: Issue }) {
  return (
    <Link
      to={issuePath(issue)}
      className={`inline-flex min-h-11 items-center rounded-md font-medium underline underline-offset-4 md:min-h-0 ${FOCUS}`}
    >
      {issueTitle(issue)}
    </Link>
  )
}

/** In the order in which they are filled in. */
function Counts({ counts }: { counts: Status['counts'] }) {
  const contacts = `${counts.contacts} contact ${counts.contacts === 1 ? 'person' : 'people'}`
  const tiles = [
    { to: setupPath.skills, label: 'Skills', count: counts.skills },
    { to: setupPath.regions, label: 'Regions', count: counts.regions },
    { to: setupPath.assetTypes, label: 'Equipment types', count: counts.asset_types },
    { to: setupPath.technicians, label: 'Technicians', count: counts.technicians },
    { to: setupPath.customers, label: 'Customers', count: counts.customers, more: contacts },
    { to: setupPath.assets, label: 'Equipment', count: counts.assets },
  ]
  return (
    <ul className="grid grid-cols-2 gap-3 lg:grid-cols-3">
      {tiles.map(({ to, label, count, more }) => (
        <li key={to}>
          <Link
            to={to}
            className={`flex h-full flex-col rounded-2xl border bg-card p-4 hover:border-primary/50 ${FOCUS}`}
          >
            <span className="text-3xl font-semibold tabular-nums">{count}</span> {label}
            {more && <span className="text-sm text-muted-foreground"> {more}</span>}
          </Link>
        </li>
      ))}
    </ul>
  )
}
