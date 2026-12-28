/** Setup data in words for an admin. */

import type { StatusWords } from '@/components/status-badge'
import { PROFICIENCIES } from '@/features/admin/words'
import type { Schemas } from '@/lib/api/client'
import { formatDay } from '@/lib/format'
import { setupPath } from './paths'

type Issue = Schemas['SetupIssueOut']

const some = (count: number, one: string, many: string) =>
  count === 1 ? `1 ${one}` : `${count} ${many}`

/** The backend's own hint says what it means, so this only names it. */
const ISSUES: Record<Schemas['IssueCode'], (count: number) => string> = {
  NO_SKILLS_DEFINED: () => 'There are no skills yet',
  NO_ASSET_TYPES: () => 'There are no equipment types yet',
  NO_TECHNICIANS: () => 'There are no technicians yet',
  NO_TECHNICIAN_READY: () => 'No technician can take a job yet',
  ASSET_TYPE_NO_SKILLS: (count) =>
    `${some(count, 'equipment type needs', 'equipment types need')} no skill`,
  TECHNICIAN_NO_SKILLS: (count) => `${some(count, 'technician has', 'technicians have')} no skills`,
  TECHNICIAN_NO_WORK_HOURS: (count) =>
    `${some(count, 'technician has', 'technicians have')} no work hours`,
  TECHNICIAN_NO_REGIONS: (count) =>
    `${some(count, 'technician has', 'technicians have')} no region`,
  TECHNICIAN_SKILL_EXPIRING: (count) =>
    `${some(count, 'technician has', 'technicians have')} a skill that ends soon or has ended`,
  NO_DEFAULT_CAPACITY: (count) =>
    `${some(count, 'technician has', 'technicians have')} no job limit`,
  CUSTOMER_NO_CONTACTS: (count) =>
    `${some(count, 'customer has', 'customers have')} no contact person`,
  CUSTOMER_NO_ASSETS: (count) => `${some(count, 'customer has', 'customers have')} no equipment`,
  INVITES_NOT_SENT: (count) =>
    `${some(count, 'person is', 'people are')} not invited to sign in yet`,
  INVITATION_FAILED: (count) => `${some(count, 'invitation', 'invitations')} could not be sent`,
  INVITATION_EXPIRED: (count) => `${some(count, 'invitation has', 'invitations have')} expired`,
  EMAIL_FAILED: (count) => `${some(count, 'email', 'emails')} could not be sent`,
}

export const issueTitle = ({ code, count }: Issue) => ISSUES[code](count)

const SCREENS: Record<Schemas['SetupScreen'], string> = {
  skills: setupPath.skills,
  asset_types: setupPath.assetTypes,
  technicians: setupPath.technicians,
  customers: setupPath.customers,
  invitations: setupPath.invitations,
  emails: setupPath.emails,
}

/** The filter that shows exactly the records that the issue counts. */
const FILTERS: Partial<Record<Schemas['IssueCode'], string>> = {
  TECHNICIAN_NO_SKILLS: 'warning=no_skills',
  TECHNICIAN_NO_WORK_HOURS: 'warning=no_work_hours',
  TECHNICIAN_NO_REGIONS: 'warning=no_regions',
  TECHNICIAN_SKILL_EXPIRING: 'warning=skill_expiring',
  CUSTOMER_NO_CONTACTS: 'missing=no_contacts',
  CUSTOMER_NO_ASSETS: 'missing=no_assets',
  INVITES_NOT_SENT: 'status=not_sent',
  INVITATION_FAILED: 'status=failed',
  INVITATION_EXPIRED: 'status=expired',
}

export function issuePath({ code, screen }: Issue) {
  const path = SCREENS[screen]
  const filter = FILTERS[code]
  return filter ? `${path}?${filter}` : path
}

export const WARNINGS: Record<Schemas['SetupWarning'], string> = {
  no_skills: 'No skills',
  no_work_hours: 'No work hours',
  no_regions: 'No region',
  skill_expiring: 'Skill ends soon or has ended',
}

export const INVITATIONS: Record<Schemas['InvitationState'], string> = {
  not_invited: 'Not invited yet',
  pending_send: 'Invitation not sent yet',
  sent: 'Invited',
  accepted: 'Can sign in',
  expired: 'Invitation expired',
  revoked: 'Invitation withdrawn',
  failed: 'Invitation could not be sent',
}

const TONES: Record<Schemas['InvitationState'], StatusWords['tone']> = {
  not_invited: 'neutral',
  pending_send: 'neutral',
  sent: 'neutral',
  accepted: 'success',
  expired: 'danger',
  revoked: 'ended',
  failed: 'danger',
}

export const invitationStatus = (state: Schemas['InvitationState']): StatusWords => ({
  label: INVITATIONS[state],
  tone: TONES[state],
})

export const PROBLEMS: Record<Schemas['InvitationProblem'], string> = {
  address_refused: 'The sign-in service did not accept this email address.',
  service_unavailable: 'The sign-in service did not answer for a long time. Send it again later.',
  unclear: 'It may have been sent already. Ask the person before you send it again.',
  refused: 'The sign-in service refused it. Send it again, or ask the people who run it.',
}

export const EMAIL_PROBLEMS: Record<Schemas['EmailProblem'], string> = {
  unclear: 'There was no clear answer, so it may have arrived.',
  service_unavailable: 'The email service did not answer for a long time. Send it again later.',
  too_old: 'It waited for days, so it was not sent.',
  refused: 'The email service refused it. Send it again, or ask the people who run it.',
}

/** "Kim was already invited." */
export const NOT_INVITED_BECAUSE: Record<Exclude<Schemas['InviteOutcome'], 'queued'>, string> = {
  already_pending: 'was already invited',
  already_active: 'can already sign in',
  switched_off: 'is switched off',
}

/** The issues of the setup home count the people of one of these. */
export const INVITATION_GROUPS: readonly {
  value: string
  label: string
  states?: readonly Schemas['InvitationState'][]
}[] = [
  {
    value: '',
    label: 'Not signed in yet',
    states: ['not_invited', 'pending_send', 'sent', 'expired', 'revoked', 'failed'],
  },
  { value: 'not_sent', label: 'Not sent yet', states: ['not_invited', 'pending_send'] },
  { value: 'sent', label: 'Invited', states: ['sent'] },
  { value: 'failed', label: 'Could not be sent', states: ['failed'] },
  { value: 'expired', label: 'Expired', states: ['expired'] },
  { value: 'revoked', label: 'Withdrawn', states: ['revoked'] },
  { value: 'accepted', label: 'Can sign in', states: ['accepted'] },
  { value: 'all', label: 'Everybody' },
]

export const GAPS: Record<Schemas['CustomerGap'], string> = {
  no_contacts: 'No contact person',
  no_assets: 'No equipment',
}

const OFF: StatusWords = { label: 'Switched off', tone: 'ended' }
const IN_USE: StatusWords = { label: 'In use', tone: 'neutral' }

export const inUse = (active: boolean) => (active ? IN_USE : OFF)

export const ASSET_STATUS: Record<Schemas['AssetStatus'], StatusWords> = {
  active: IN_USE,
  retired: { label: 'Retired', tone: 'ended' },
}

/** In lists: what is in use comes first, and the rest only when somebody asks for it. */
export const SHOWN = [
  ['', 'In use'],
  ['off', 'Switched off'],
  ['all', 'All'],
] as const

/** What the list asks the API for. Undefined: everything. */
export function isShown(parameter: string | null): boolean | undefined {
  if (parameter === 'all') return undefined
  return parameter !== 'off'
}

export const ALL = ['', 'All'] as const

export const WEEKDAYS = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
] as const

const SAVED_WITH: Record<Schemas['SetupSaved']['warnings'][number], string> = {
  duplicate_serial_number:
    'Other equipment has the same manufacturer and serial number. Check that it is not here twice.',
  person_details_kept:
    'Name and phone stay as they were, because this person signs in and looks after them.',
}

export const savedWith = ({ warnings }: Schemas['SetupSaved']) =>
  warnings.map((warning) => SAVED_WITH[warning])

/** "Water pump · PUMP-1" */
export const assetName = ({ asset_type_name, external_ref }: Schemas['AssetOut']) =>
  [asset_type_name, external_ref].filter(Boolean).join(' · ')

export const describeSkill = ({
  proficiency,
  valid_until,
}: Pick<Schemas['TechnicianSkillOut'], 'proficiency' | 'valid_until'>) =>
  [PROFICIENCIES[proficiency], valid_until && `valid until ${formatDay(valid_until)}`]
    .filter(Boolean)
    .join(', ')

/** "Pumps, Electrical work (good to have)", the required ones first. */
export function describeNeeds(needs: Pick<Schemas['NeededSkillOut'], 'name' | 'requirement'>[]) {
  const first = needs.filter(({ requirement }) => requirement === 'required')
  const second = needs.filter(({ requirement }) => requirement === 'preferred')
  return [
    ...first.map(({ name }) => name),
    ...second.map(({ name }) => `${name} (good to have)`),
  ].join(', ')
}
