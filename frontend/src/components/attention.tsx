import type { ReactNode } from 'react'

/** Something waits for this person. Nothing else is amber (Doc 10 §15). */
export function Attention({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section
      aria-label={title}
      className="flex flex-col items-start gap-3 rounded-2xl bg-attention p-4 text-attention-foreground"
    >
      <h2 className="text-xl font-semibold">{title}</h2>
      {children}
    </section>
  )
}
