import { DateTime, Day } from '@/components/date-time'
import { Section } from '@/components/section'
import { Button } from '@/components/ui/button'
import { skillName } from '@/features/work-orders/words'
import type { Schemas } from '@/lib/api/client'
import { JOB_WARNINGS, jobs, PROFICIENCIES, whyNot, whyRanked } from './words'

type Technician = Schemas['TechnicianAssessment']

interface AssignmentProps {
  technicians: Schemas['AssignmentCandidates']
  canChoose: boolean
  onChoose: (technician: Technician) => void
  onCheckAgain: () => void
  isChecking: boolean
}

/** Who can do the job, best fit first, and who cannot, both with the reasons. The backend says
 * who and in which order; no model ranks them. */
export function Assignment({
  technicians: { eligible, not_eligible, warnings },
  canChoose,
  onChoose,
  onCheckAgain,
  isChecking,
}: AssignmentProps) {
  return (
    <>
      <Section
        title="Who can do it, best fit first"
        action={
          <Button variant="outline" aria-busy={isChecking} onClick={onCheckAgain}>
            {isChecking ? 'Checking…' : 'Check again'}
          </Button>
        }
      >
        {warnings.map((warning) => (
          <p key={warning} className="mb-3 rounded-lg bg-muted px-4 py-3">
            {JOB_WARNINGS[warning]}
          </p>
        ))}
        {eligible.length === 0 ? (
          <div className="flex flex-col gap-2 rounded-2xl border border-dashed bg-card p-6">
            <p className="font-medium">Nobody can take this job now</p>
            <p className="max-w-prose text-muted-foreground">
              Below you see why. The job waits here until somebody is free again: for example when
              another job is finished, or when you take one away from a technician. Then check
              again. You can also change which skills the job needs.
            </p>
          </div>
        ) : (
          <ul className="flex flex-col gap-3">
            {eligible.map((technician) => (
              <li
                key={technician.technician_id}
                className="flex flex-col gap-3 rounded-2xl border bg-card p-4 sm:flex-row sm:items-start sm:justify-between"
              >
                <div className="min-w-0">
                  <h3 className="font-medium wrap-anywhere">
                    {technician.rank !== null && (
                      <span className="mr-1 text-muted-foreground tabular-nums">
                        {technician.rank}.{' '}
                      </span>
                    )}
                    <span>{technician.name}</span>
                  </h3>
                  <WhyHere technician={technician} />
                  <Strengths technician={technician} />
                </div>
                {canChoose && (
                  <Button className="shrink-0" onClick={() => onChoose(technician)}>
                    Choose {technician.name}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Section>
      {not_eligible.length > 0 && (
        <Section title="Who cannot do it">
          <ul className="divide-y rounded-2xl border bg-card">
            {not_eligible.map((technician) => (
              <li key={technician.technician_id} className="px-4 py-3">
                <h3 className="font-medium wrap-anywhere">{technician.name}</h3>
                <ul className="text-sm text-muted-foreground">
                  {whyNot(technician).map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </>
  )
}

const held = (skills: Schemas['HeldSkillOut'][]) =>
  skills.map(({ code, proficiency, valid_until }, index) => (
    <span key={code}>
      {index > 0 && ', '}
      {skillName(code)} ({PROFICIENCIES[proficiency]}
      {valid_until && (
        <>
          , valid until <Day on={valid_until} />
        </>
      )}
      )
    </span>
  ))

function WhyHere({ technician }: { technician: Technician }) {
  const reasons = whyRanked(technician)
  if (reasons.length === 0) return null
  return <p className="mt-1 text-sm">{reasons.join(' · ')}</p>
}

function Strengths({ technician }: { technician: Technician }) {
  const { matched_skills, preferred_skills, region_matches, next_available_start } = technician
  return (
    <ul className="mt-1 text-sm text-muted-foreground">
      {matched_skills.length > 0 && <li>Skills: {held(matched_skills)}</li>}
      {preferred_skills.length > 0 && <li>Also good to have: {held(preferred_skills)}</li>}
      {region_matches && <li>Works in this region</li>}
      <li>Open jobs: {jobs(technician)}</li>
      {next_available_start && (
        <li>
          Next working time: <DateTime at={next_available_start} />
        </li>
      )}
    </ul>
  )
}
