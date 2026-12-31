/** Which skills a technician has, and where they work. */

import { useState } from 'react'
import { useController, useFieldArray } from 'react-hook-form'
import { Trash2 } from 'lucide-react'
import { z } from 'zod'
import { Choice, ChoiceField, Field } from '@/components/forms/field'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { useActionForm } from '@/components/forms/use-action-form'
import { useSeenVersion } from '@/components/forms/use-seen-version'
import { LoadingState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect } from '@/components/ui/native-select'
import { PROFICIENCIES } from '@/features/admin/words'
import type { Schemas } from '@/lib/api/client'
import {
  useSetTechnicianRegions,
  useSetTechnicianSkills,
  useWholeCatalog,
  type Technician,
} from './queries'
import { tellSaved } from './saved'
import { describeSkill } from './words'

interface DialogProps {
  /** The latest state. */
  technician: Technician
  onClose: () => void
}

const LEVELS = Object.entries(PROFICIENCIES)

const skillsSchema = z.object({
  skills: z.array(
    z.object({
      skill_id: z.string(),
      name: z.string(),
      proficiency: z.string(),
      valid_until: z.string(),
    }),
  ),
})

export function TechnicianSkillsDialog({ technician, onClose }: DialogProps) {
  const [before] = useState(() =>
    technician.skills.map(({ id, name, proficiency, valid_until }) => ({
      skill_id: id,
      name,
      proficiency: proficiency as string,
      valid_until: valid_until ?? '',
    })),
  )
  const all = useWholeCatalog('skills')
  const { version, hasChanged, onError } = useSeenVersion(technician.version)
  const { form, submit, error, isPending } = useActionForm({
    schema: skillsSchema,
    defaultValues: { skills: before },
    action: useSetTechnicianSkills(technician.id),
    input: ({ skills }) => ({
      expected_version: version,
      skills: skills.map(({ skill_id, proficiency, valid_until }) => ({
        skill_id,
        proficiency: proficiency as Schemas['Proficiency'],
        valid_until: valid_until || null,
      })),
    }),
    onError,
    onDone: (result) => {
      tellSaved(result, 'The skills were saved.')
      onClose()
    },
  })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'skills' })

  return (
    <FormDialog
      title={`Skills of ${technician.name}`}
      description="A skill with a date counts until that day. Without a date, it does not end."
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && (
        <Latest
          values={
            technician.skills.length > 0
              ? technician.skills.map((skill) => ({
                  label: skill.name,
                  value: describeSkill(skill),
                }))
              : [{ label: 'Skills', value: 'none' }]
          }
        />
      )}
      {fields.length === 0 ? (
        <p className="text-muted-foreground">No skills yet.</p>
      ) : (
        <ul aria-label="Chosen skills" className="flex flex-col gap-3">
          {fields.map(({ id, name }, index) => (
            <li key={id} className="rounded-lg border bg-card p-3">
              <div className="flex items-center justify-between gap-2">
                <p className="min-w-0 font-medium wrap-anywhere">{name}</p>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`Remove ${name}`}
                  onClick={() => remove(index)}
                >
                  <Trash2 aria-hidden />
                </Button>
              </div>
              <div className="mt-1 grid grid-cols-2 items-start gap-3">
                <Field label="Level">
                  {(control) => (
                    <NativeSelect
                      {...control}
                      aria-label={`Level of ${name}`}
                      {...form.register(`skills.${index}.proficiency`)}
                    >
                      {LEVELS.map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </NativeSelect>
                  )}
                </Field>
                <Field label="Valid until">
                  {(control) => (
                    <Input
                      type="date"
                      {...control}
                      aria-label={`Valid until: ${name}`}
                      {...form.register(`skills.${index}.valid_until`)}
                    />
                  )}
                </Field>
              </div>
            </li>
          ))}
        </ul>
      )}
      <QueryState query={all} loading={<LoadingState rows={1} />}>
        {(entries) => {
          const chosen = new Set(fields.map(({ skill_id }) => skill_id))
          // One that was switched off can stay, but nobody new gets it.
          const had = new Set(before.map(({ skill_id }) => skill_id))
          const free = entries.filter(
            ({ id, active }) => !chosen.has(id) && (active || had.has(id)),
          )
          if (entries.length === 0) return <p>There are no skills to choose from yet.</p>
          if (free.length === 0) return null
          return (
            <Field label="Add a skill">
              {(control) => (
                <NativeSelect
                  {...control}
                  value=""
                  onChange={({ target }) => {
                    const skill = free.find(({ id }) => id === target.value)
                    if (!skill) return
                    append(
                      {
                        skill_id: skill.id,
                        name: skill.name,
                        proficiency: 'qualified',
                        valid_until: '',
                      },
                      { shouldFocus: false },
                    )
                  }}
                >
                  <option value="">Choose…</option>
                  {free.map(({ id, name }) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </NativeSelect>
              )}
            </Field>
          )
        }}
      </QueryState>
    </FormDialog>
  )
}

const regionsSchema = z.object({ regions: z.array(z.string()) })

export function TechnicianRegionsDialog({ technician, onClose }: DialogProps) {
  const [before] = useState(() => technician.regions.map(({ id }) => id))
  const all = useWholeCatalog('regions')
  const { version, hasChanged, onError } = useSeenVersion(technician.version)
  const { form, submit, error, isPending } = useActionForm({
    schema: regionsSchema,
    defaultValues: { regions: before },
    action: useSetTechnicianRegions(technician.id),
    input: ({ regions }) => ({
      expected_version: version,
      regions: regions.map((region_id) => ({ region_id })),
    }),
    onError,
    onDone: (result) => {
      tellSaved(result, 'The regions were saved.')
      onClose()
    },
  })
  const { field } = useController({ control: form.control, name: 'regions' })
  return (
    <FormDialog
      title={`Regions of ${technician.name}`}
      submitLabel="Save"
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      {hasChanged && (
        <Latest
          values={[
            {
              label: 'Regions',
              value: technician.regions.map(({ name }) => name).join(', ') || 'none',
            },
          ]}
        />
      )}
      <QueryState query={all} loading={<LoadingState rows={2} />}>
        {(entries) => {
          const usable = entries.filter(({ id, active }) => active || before.includes(id))
          if (usable.length === 0) return <p>There are no regions to choose from yet.</p>
          return (
            <ChoiceField label="Where do they work?">
              {usable.map(({ id, name }) => (
                <Choice
                  key={id}
                  type="checkbox"
                  title={name}
                  checked={field.value.includes(id)}
                  onChange={({ target }) =>
                    field.onChange(
                      target.checked
                        ? [...field.value, id]
                        : field.value.filter((one) => one !== id),
                    )
                  }
                />
              ))}
            </ChoiceField>
          )
        }}
      </QueryState>
    </FormDialog>
  )
}
