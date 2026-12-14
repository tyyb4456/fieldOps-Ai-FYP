import { useState } from 'react'
import { useWatch } from 'react-hook-form'
import type { UseMutationResult } from '@tanstack/react-query'
import { Check, Plus, Star } from 'lucide-react'
import { z } from 'zod'
import { FormDialog } from '@/components/forms/form-dialog'
import { Latest } from '@/components/forms/latest'
import { useActionForm } from '@/components/forms/use-action-form'
import type { useSeenVersion } from '@/components/forms/use-seen-version'
import { LoadingState, QueryState } from '@/components/states'
import type { Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import { cn } from '@/lib/utils'
import { useWholeCatalog } from './setup/queries'

type Requirement = Schemas['SkillRequirement']
type Level = Requirement | 'none'

export interface Need {
  id: string
  name: string
  requirement: Requirement
}

/** A tap goes one step further, and from the last one back to the first. */
const NEXT: Record<Level, Level> = { none: 'required', required: 'preferred', preferred: 'none' }
const LEVELS: Record<Level, { label: string; icon: typeof Check; className: string }> = {
  required: {
    label: 'required',
    icon: Check,
    className: 'border-primary bg-primary text-primary-foreground',
  },
  preferred: {
    label: 'good to have',
    icon: Star,
    className: 'border-primary bg-accent text-accent-foreground',
  },
  none: {
    label: 'not needed',
    icon: Plus,
    className: 'border-border bg-background text-muted-foreground',
  },
}

const schema = z.object({ needs: z.record(z.string(), z.string()) })

interface SkillNeedsDialogProps<Result> {
  title: string
  description: string
  /** What was saved when the dialog was opened. */
  needs: Need[]
  /** What is saved now, after somebody else was faster. */
  latest: Need[] | undefined
  seen: ReturnType<typeof useSeenVersion>
  allowed?: boolean
  action: UseMutationResult<Result, ApiError, Schemas['RequiredSkillsBody']>
  onDone: (result: Result) => void
  onClose: () => void
}

/** Every skill as required, good to have, or not needed. For a type of equipment and a job. */
export function SkillNeedsDialog<Result>({
  title,
  description,
  needs: opened,
  latest,
  seen,
  allowed,
  action,
  onDone,
  onClose,
}: SkillNeedsDialogProps<Result>) {
  const [before] = useState(() =>
    Object.fromEntries(opened.map(({ id, requirement }) => [id, requirement as string])),
  )
  const skills = useWholeCatalog('skills')
  // Said once after each tap, because a screen reader does not repeat the name of a button.
  const [said, setSaid] = useState('')
  const { form, submit, error, isPending } = useActionForm({
    schema,
    defaultValues: { needs: before },
    action,
    input: ({ needs }) => ({
      expected_version: seen.version,
      skills: Object.entries(needs)
        .filter(([, level]) => level !== 'none')
        .map(([skill_id, level]) => ({ skill_id, requirement: level as Requirement })),
    }),
    onError: seen.onError,
    onDone: (result) => {
      onClose()
      onDone(result)
    },
  })
  const needs = useWatch({ control: form.control, name: 'needs' }) as Record<string, Level>

  return (
    <FormDialog
      title={title}
      description={description}
      submitLabel="Save"
      allowed={allowed}
      error={error}
      isPending={isPending}
      onSubmit={submit}
      onClose={onClose}
    >
      <Latest
        values={latest?.map(({ name, requirement }) => ({
          label: name,
          value: LEVELS[requirement].label,
        }))}
      />
      <p className="text-sm text-muted-foreground">
        Tap a skill to change it: required, good to have, not needed.
      </p>
      <QueryState query={skills} loading={<LoadingState rows={1} />}>
        {(all) => {
          // One that was switched off stays where it is used, but cannot be added.
          const usable = all.filter(({ id, active }) => active || id in before)
          if (usable.length === 0) return <p>There are no skills yet. Add them in the setup.</p>
          return (
            <ul aria-label="Skills" className="flex flex-wrap gap-2">
              {usable.map(({ id, name }) => {
                const level = needs[id] ?? 'none'
                const { label, icon: Icon, className } = LEVELS[level]
                return (
                  <li key={id} className="min-w-0">
                    <button
                      type="button"
                      className={cn(
                        'flex min-h-11 items-center gap-2 rounded-full border px-4 py-1.5 text-left text-sm font-medium wrap-anywhere outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-9',
                        className,
                      )}
                      onClick={() => {
                        const next = NEXT[level]
                        form.setValue('needs', { ...needs, [id]: next })
                        setSaid(`${name}: ${LEVELS[next].label}`)
                      }}
                    >
                      <Icon aria-hidden className="size-4 shrink-0" />
                      {name}: {label}
                    </button>
                  </li>
                )
              })}
            </ul>
          )
        }}
      </QueryState>
      <p role="status" className="sr-only">
        {said}
      </p>
    </FormDialog>
  )
}
