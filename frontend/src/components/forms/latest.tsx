import type { LatestValue } from '@/lib/changes'

interface LatestProps {
  /** Undefined: it has not changed in the meantime. */
  values: LatestValue[] | undefined
}

/** In a form, after somebody else was faster: what is saved now. What was typed stays below. */
export function Latest({ values }: LatestProps) {
  if (!values) return null
  return (
    <section aria-label="Saved now" className="rounded-lg bg-muted px-4 py-3">
      <p className="font-medium">
        {values.length > 0
          ? 'Somebody else changed this. Saved now:'
          : 'Somebody else changed this, but none of what is below.'}
      </p>
      {values.length > 0 && (
        <ul className="mt-1">
          {values.map(({ label, value }) => (
            <li key={label} className="wrap-anywhere">
              {label}: {value}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
