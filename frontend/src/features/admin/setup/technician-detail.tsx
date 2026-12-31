import { useState, type ReactNode } from 'react'
import { Facts } from '@/components/facts'
import { Section } from '@/components/section'
import { StatusBadge } from '@/components/status-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { TimeOff } from '@/features/time-off/time-off'
import { InvitationAccess } from './invitation-access'
import { useMayEdit, type Technician } from './queries'
import { ChangeTechnicianDialog, SwitchTechnicianDialog } from './technician-dialogs'
import { TechnicianRegionsDialog, TechnicianSkillsDialog } from './technician-links'
import { describeSkill, INVITATIONS, inUse, WARNINGS } from './words'
import { Week, WorkHoursDialog } from './work-hours-dialog'

const DIALOGS = {
  profile: ChangeTechnicianDialog,
  skills: TechnicianSkillsDialog,
  regions: TechnicianRegionsDialog,
  hours: WorkHoursDialog,
  switch: SwitchTechnicianDialog,
}
type Open = keyof typeof DIALOGS | null

export function TechnicianDetail({ technician }: { technician: Technician }) {
  const [open, setOpen] = useState<Open>(null)
  const mayEdit = useMayEdit()
  const { status, skills, regions, warnings, effective_time_zone, open_work_orders } = technician
  const isOff = status === 'inactive'
  const OpenDialog = open && DIALOGS[open]

  const change = (what: Exclude<Open, null>, label: string): ReactNode =>
    mayEdit && (
      <Button variant="outline" aria-label={label} onClick={() => setOpen(what)}>
        Change
      </Button>
    )

  return (
    <div className="flex flex-col gap-10">
      {(isOff || warnings.length > 0) && (
        <div className="-mt-2 flex flex-wrap gap-2">
          {isOff && <StatusBadge {...inUse(false)} />}
          {warnings.map((warning) => (
            <Badge key={warning} variant="outline">
              {WARNINGS[warning]}
            </Badge>
          ))}
        </div>
      )}
      <div className="grid gap-x-8 gap-y-10 lg:grid-cols-2">
        <Section title="Profile" action={change('profile', 'Change the profile')}>
          <Facts
            facts={[
              { label: 'Employee reference', value: technician.employee_ref ?? 'None' },
              { label: 'Email', value: technician.email },
              { label: 'Phone', value: technician.phone ?? 'None' },
              {
                label: 'Time zone',
                value: technician.time_zone ?? `${effective_time_zone} (your organization)`,
              },
              {
                label: 'Open jobs',
                value: open_work_orders.length > 0 ? open_work_orders.join(', ') : 'None',
              },
              {
                label: 'Most open jobs',
                value: technician.max_active_jobs ?? 'The limit of your organization, if any',
              },
            ]}
          />
        </Section>
        <Section title="Sign-in">
          {technician.invitation ? (
            <InvitationAccess invitation={technician.invitation} />
          ) : (
            <p className="text-muted-foreground">{INVITATIONS[technician.invitation_status]}.</p>
          )}
        </Section>
        <Section title="Work hours" action={change('hours', 'Change the work hours')}>
          <p className="mb-3 text-sm text-muted-foreground">
            On the clock of {effective_time_zone}.
          </p>
          <Week technician={technician} />
        </Section>
        <Section title="Skills" action={change('skills', 'Change the skills')}>
          {skills.length > 0 ? (
            <ul className="divide-y rounded-2xl border bg-card">
              {skills.map((skill) => (
                <li key={skill.id} className="px-4 py-3">
                  <p className="font-medium wrap-anywhere">{skill.name}</p>
                  <p className="text-sm text-muted-foreground">{describeSkill(skill)}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">
              No skills yet. Without them, there are no jobs that need one.
            </p>
          )}
        </Section>
        <Section title="Regions" action={change('regions', 'Change the regions')}>
          {regions.length > 0 ? (
            <ul className="flex flex-wrap gap-2">
              {regions.map(({ id, name }) => (
                <li key={id}>
                  <Badge variant="secondary" className="px-3 py-1 text-sm">
                    {name}
                  </Badge>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-muted-foreground">No regions.</p>
          )}
        </Section>
      </div>
      <TimeOff title="Time off" whose={technician.id} mayChange={mayEdit} />
      {mayEdit && (
        <Section title={isOff ? 'Switched off' : 'Switch off'}>
          <div className="flex flex-col items-start gap-3">
            <p className="max-w-prose text-muted-foreground">
              {isOff
                ? 'This technician gets no new jobs.'
                : open_work_orders.length > 0
                  ? `This is possible when there are no open jobs any more. Now: ${open_work_orders.join(', ')}. Take them away in their complaints first.`
                  : 'For somebody who takes no more jobs. Everything they did stays.'}
            </p>
            {(isOff || open_work_orders.length === 0) && (
              <Button variant={isOff ? 'outline' : 'destructive'} onClick={() => setOpen('switch')}>
                {isOff ? 'Switch on again' : 'Switch off technician'}
              </Button>
            )}
          </div>
        </Section>
      )}
      {OpenDialog && <OpenDialog technician={technician} onClose={() => setOpen(null)} />}
    </div>
  )
}
