import type { ReactNode } from 'react'

interface NoticeProps {
  title: string
  children?: ReactNode
  /** Announced at once by screen readers. */
  alert?: boolean
}

/** A full-page message, for example when someone has no access yet. */
export function Notice({ title, children, alert = false }: NoticeProps) {
  return (
    <main
      role={alert ? 'alert' : undefined}
      className="flex min-h-svh flex-col items-center justify-center gap-4 p-6 text-center"
    >
      <h1 className="text-3xl font-semibold">{title}</h1>
      <div className="flex max-w-md flex-col items-center gap-4 text-pretty text-muted-foreground">
        {children}
      </div>
    </main>
  )
}

export function LoadingPage() {
  return (
    <main className="flex min-h-svh flex-col items-center justify-center gap-4 p-6">
      <div aria-hidden className="h-4 w-48 overflow-hidden rounded-full bg-area/50">
        <div className="h-full w-2/5 rounded-full bg-liquid motion-safe:animate-flow" />
      </div>
      <p role="status" className="text-muted-foreground">
        Loading…
      </p>
    </main>
  )
}
