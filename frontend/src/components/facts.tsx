import type { ReactNode } from 'react'

export interface Fact {
  label: string
  value: ReactNode
}

/** Names and values, in two columns where there is room. */
export function Facts({ facts }: { facts: Fact[] }) {
  return (
    <dl className="divide-y rounded-2xl border bg-card">
      {facts.map(({ label, value }) => (
        <div key={label} className="grid gap-x-6 gap-y-1 px-4 py-3 sm:grid-cols-[10rem_1fr]">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 font-medium wrap-anywhere">{value}</dd>
        </div>
      ))}
    </dl>
  )
}
