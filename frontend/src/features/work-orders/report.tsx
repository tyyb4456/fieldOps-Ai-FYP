import { DateTime } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { StatusBadge } from '@/components/status-badge'
import { symptomName } from '@/features/complaints/words'
import type { Schemas } from '@/lib/api/client'
import { BLOCKER_ENDS, BLOCKER_REASONS, OUTCOMES, skillName, UPDATE_TYPES } from './words'

/** Entries of a report, one below the other. */
export const Lines = ({ texts }: { texts: string[] }) => (
  <ul className="flex flex-col gap-1">
    {texts.map((text, index) => (
      <li key={index} className="whitespace-pre-wrap">
        {text}
      </li>
    ))}
  </ul>
)

/** What a technician reported. */
export function Report({ report }: { report: Schemas['ReportOut'] }) {
  const texts = [
    ['Why', report.outcome_explanation],
    ['Work done', report.work_performed],
    ['What was seen', report.observations],
    ['Parts used', report.parts_used],
    ['Notes', report.technician_notes],
    ['Still missing', report.missing_fields.map(symptomName)],
  ] as const
  const facts: Fact[] = [
    {
      label: 'Result',
      value: report.outcome ? <StatusBadge {...OUTCOMES[report.outcome]} /> : 'Not said',
    },
    ...texts
      .filter(([, value]) => value && value.length > 0)
      .map(([label, value]) => ({
        label,
        value: typeof value === 'string' ? value : <Lines texts={[...value!]} />,
      })),
    {
      label: 'Sent',
      value: (
        <>
          <DateTime at={report.submitted_at} /> by {report.submitted_by}
          {report.version > 1 && ` (version ${report.version})`}
        </>
      ),
    },
  ]
  return <Facts facts={facts} />
}

/** Every version, newest first. */
export function Reports({ reports }: { reports: Schemas['ReportOut'][] }) {
  return (
    <div className="flex flex-col gap-4">
      {reports.toReversed().map((report) => (
        <div key={report.submission_id} className="flex flex-col gap-3">
          <h3 className="font-medium">
            {reports.length > 1 ? `Report, version ${report.version}` : 'Report'}
          </h3>
          <Report report={report} />
        </div>
      ))}
    </div>
  )
}

/** What was written down during the work, from every technician. */
export function WorkUpdates({ updates }: { updates: Schemas['WorkUpdateOut'][] }) {
  return (
    <ul className="flex flex-col gap-3">
      {updates.map((update) => (
        <li key={update.update_id} className="rounded-lg bg-muted p-4">
          <p className="wrap-anywhere whitespace-pre-wrap">
            <span className="font-medium">{UPDATE_TYPES[update.observation_type]}:</span>{' '}
            {update.description}
            {update.value !== null && ` ${update.value} ${update.unit ?? ''}`}
          </p>
          <p className="mt-1 text-sm text-muted-foreground">
            {update.author_name} · <DateTime at={update.observed_at ?? update.created_at} />
          </p>
        </li>
      ))}
    </ul>
  )
}

/** Why the technician cannot go on, in their own words. */
export function BlockerText({ blocker }: { blocker: Schemas['BlockerOut'] }) {
  return (
    <>
      <p className="wrap-anywhere whitespace-pre-wrap">
        <span className="font-medium">{BLOCKER_REASONS[blocker.reason]}:</span>{' '}
        {blocker.description}
      </p>
      <p className="text-sm text-muted-foreground">
        {blocker.reported_by} · <DateTime at={blocker.reported_at} />
        {blocker.ended_at && blocker.ended_how && (
          <>
            {' '}
            · Ended <DateTime at={blocker.ended_at} />: {BLOCKER_ENDS[blocker.ended_how]}
          </>
        )}
      </p>
    </>
  )
}

/** The ones that ended. */
export function EarlierBlockers({ blockers }: { blockers: Schemas['BlockerOut'][] }) {
  return (
    <ul className="flex flex-col gap-3">
      {blockers.map((blocker) => (
        <li key={blocker.blocker_id} className="flex flex-col gap-1 rounded-lg bg-muted p-4">
          <BlockerText blocker={blocker} />
        </li>
      ))}
    </ul>
  )
}

/** Only shown. Changing them follows in Phase 4.5. */
export function RequiredSkills({ skills }: { skills: Schemas['RequiredSkillOut'][] }) {
  if (skills.length === 0) return 'None'
  return skills
    .toSorted((a, b) => b.requirement.localeCompare(a.requirement))
    .map(
      ({ code, requirement }) =>
        skillName(code) + (requirement === 'preferred' ? ' (good to have)' : ''),
    )
    .join(', ')
}
