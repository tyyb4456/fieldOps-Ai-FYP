import type { ReactNode } from 'react'
import { ChevronRight, CircleCheck } from 'lucide-react'
import { Link } from 'react-router'
import { LoadMore } from '@/components/load-more'
import { Section } from '@/components/section'
import { LoadingState, QueryState } from '@/components/states'
import type { useOpenQuestions } from './queries'
import type { Question } from './use-answer'

interface WaitingProps {
  query: ReturnType<typeof useOpenQuestions>
  /** `WaitingCard`s that are no questions. They come first. */
  first?: ReactNode[]
  /** When there is nothing here, but something else on the page waits. */
  empty?: string
  children: (question: Question) => ReactNode
}

/** "Needs your attention" on the home of a customer or a technician. */
export function Waiting({
  query,
  first = [],
  empty = 'Nothing waits for you.',
  children,
}: WaitingProps) {
  return (
    <Section title="Needs your attention">
      <QueryState
        query={query}
        loading={<LoadingState rows={1} />}
        isEmpty={(items) => items.length + first.length === 0}
        empty={
          <p className="flex items-center gap-2 text-muted-foreground">
            <CircleCheck aria-hidden className="size-5 shrink-0 text-success-foreground" />
            <span>{empty}</span>
          </p>
        }
      >
        {(items) => (
          <>
            <ul className="flex flex-col gap-3">
              {first}
              {items.map(children)}
            </ul>
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </Section>
  )
}

interface WaitingCardProps {
  to: string
  title: string
  children?: ReactNode
}

/** It is answered on the page behind the link, where the person also sees what it is about. */
export function WaitingCard({ to, title, children }: WaitingCardProps) {
  return (
    <li className="relative rounded-2xl bg-attention p-4 pr-12 text-attention-foreground has-focus-visible:ring-3 has-focus-visible:ring-ring/50">
      <Link
        to={to}
        className="font-heading text-lg font-semibold underline-offset-4 outline-none after:absolute after:inset-0 hover:underline"
      >
        {title}
      </Link>
      {children && <p className="mt-1 line-clamp-2 wrap-anywhere">{children}</p>}
      <ChevronRight aria-hidden className="absolute top-1/2 right-4 size-5 -translate-y-1/2" />
    </li>
  )
}
