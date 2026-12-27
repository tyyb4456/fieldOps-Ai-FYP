import type { ReactNode } from 'react'
import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router'

interface PageProps {
  title: string
  /** The page above this one. */
  back?: { to: string; label: string }
  /** The main action of the page. */
  action?: ReactNode
  /** False: something else on the page names the browser tab. */
  hasOwnTitle?: boolean
  children?: ReactNode
}

/** The title is also the name of the browser tab, so people hear and see where they are. */
export function Page({ title, back, action, hasOwnTitle = true, children }: PageProps) {
  return (
    <>
      {hasOwnTitle && <title>{`${title} – FieldOps AI`}</title>}
      {back && (
        <Link
          to={back.to}
          className="-ml-1 inline-flex min-h-11 items-center gap-1 rounded-md px-1 text-sm text-muted-foreground outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-9 print:hidden"
        >
          <ArrowLeft aria-hidden className="size-4" />
          {back.label}
        </Link>
      )}
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight break-words">{title}</h1>
        {action}
      </div>
      {children}
    </>
  )
}
