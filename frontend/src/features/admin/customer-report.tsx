import { Section } from '@/components/section'
import { Choice, ChoiceField } from '@/components/forms/field'
import { FilePreview } from '@/features/files/saved-files'
import { size } from '@/features/files/words'
import type { Schemas } from '@/lib/api/client'
import type { Review } from './queries'
import type { ReportChoices } from './report-choices'

const toggled = <T,>(all: T[], one: T) =>
  all.includes(one) ? all.filter((other) => other !== one) : [...all, one]

interface CustomerReportProps {
  report: Schemas['ReportOut']
  files: Review['shareable_files']
  choices: ReportChoices
  onChange: (choices: ReportChoices) => void
}

/** The report for the customer, before it is accepted. What is selected is what they read. */
export function CustomerReport({ report, files, choices, onChange }: CustomerReportProps) {
  const { work_performed, parts_used, observations } = report
  const { hidden_work, hidden_parts, shown_observations, file_ids } = choices
  const visibleWork = work_performed.length - hidden_work.length
  return (
    <Section title="What the customer will see">
      <div className="flex flex-col gap-6">
        <p className="text-muted-foreground">
          The reference, the equipment, the date, “Fixed”, and what is selected here, word for word.
          Never the technician’s name or notes. The customer sees it when the job is finished.
        </p>
        <ChoiceField
          label="Work done"
          hint={work_performed.length > 1 ? 'At least one line stays.' : undefined}
        >
          {work_performed.map((text, index) => {
            const isShown = !hidden_work.includes(index)
            return (
              <Choice
                key={index}
                type="checkbox"
                title={text}
                checked={isShown}
                disabled={isShown && visibleWork === 1}
                onChange={() => onChange({ ...choices, hidden_work: toggled(hidden_work, index) })}
              />
            )
          })}
        </ChoiceField>
        {parts_used.length > 0 && (
          <ChoiceField label="Parts used">
            {parts_used.map((text, index) => (
              <Choice
                key={index}
                type="checkbox"
                title={text}
                checked={!hidden_parts.includes(index)}
                onChange={() =>
                  onChange({ ...choices, hidden_parts: toggled(hidden_parts, index) })
                }
              />
            ))}
          </ChoiceField>
        )}
        {observations.length > 0 && (
          <ChoiceField label="What was seen" hint="Not shown unless you select it.">
            {observations.map((text, index) => (
              <Choice
                key={index}
                type="checkbox"
                title={text}
                checked={shown_observations.includes(index)}
                onChange={() =>
                  onChange({ ...choices, shown_observations: toggled(shown_observations, index) })
                }
              />
            ))}
          </ChoiceField>
        )}
        {files.length > 0 && (
          <ChoiceField
            label="Photos and files of the technician"
            hint="Not shown unless you select them. The customer also reads the name and the description."
          >
            <div className="grid gap-3 sm:grid-cols-2">
              {files.map((file) => (
                <div key={file.id} className="flex min-w-0 flex-col justify-end gap-2">
                  {file.has_preview && <FilePreview file={file} />}
                  <Choice
                    type="checkbox"
                    title={file.file_name}
                    detail={file.description ?? size(file.size_bytes)}
                    checked={file_ids.includes(file.id)}
                    onChange={() => onChange({ ...choices, file_ids: toggled(file_ids, file.id) })}
                  />
                </div>
              ))}
            </div>
          </ChoiceField>
        )}
      </div>
    </Section>
  )
}
