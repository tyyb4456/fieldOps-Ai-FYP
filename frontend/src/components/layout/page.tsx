import type { ReactNode } from 'react'

interface PageProps {
  title: string
  /** The main action of the page. */
  action?: ReactNode
  children?: ReactNode
}

/** The title is also the name of the browser tab, so people hear and see where they are. */
export function Page({ title, action, children }: PageProps) {
  return (
    <>
      <title>{`${title} – FieldOps AI`}</title>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight break-words">{title}</h1>
        {action}
      </div>
      {children}
    </>
  )
}
