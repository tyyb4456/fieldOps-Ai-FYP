import type { ReactNode } from 'react'

/**
 * Only what the person changed, for a PATCH. An emptied field is null, which clears it. What is
 * not sent stays as it is, so a value that somebody else changed is not put back.
 */
export function changes<Values extends Record<string, string>>(before: Values, values: Values) {
  return Object.fromEntries(
    Object.entries(values)
      .filter(([name, value]) => value.trim() !== before[name]!.trim())
      .map(([name, value]) => [name, value.trim() || null]),
  ) as Partial<Record<keyof Values, string | null>>
}

/** For a new record: every field that has something in it. */
export function filled<Values extends Record<string, string>>(values: Values) {
  return Object.fromEntries(
    Object.entries(values)
      .map(([name, value]) => [name, value.trim()] as const)
      .filter(([, value]) => value),
  ) as Partial<Record<keyof Values, string>>
}

export interface LatestValue {
  label: string
  value: ReactNode
}

/** The fields that somebody else changed since the form was opened. */
export function changedSince<Values extends Record<string, string>>(
  before: Values,
  now: Values,
  labels: Partial<Record<keyof Values, string>>,
): LatestValue[] {
  return Object.entries(labels)
    .filter(([name]) => before[name] !== now[name])
    .map(([name, label]) => ({ label: label!, value: now[name] || 'empty' }))
}
