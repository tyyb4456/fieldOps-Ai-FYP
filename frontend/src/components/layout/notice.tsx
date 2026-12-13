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
      <h1 className="text-2xl font-semibold tracking-tight text-balance">{title}</h1>
      <div className="flex max-w-md flex-col items-center gap-4 text-pretty text-muted-foreground">
        {children}
      </div>
    </main>
  )
}

export function LoadingPage() {
  return (
    <main className="flex min-h-svh items-center justify-center p-6">
      <p role="status" className="text-muted-foreground">
        Loading…
      </p>
    </main>
  )
}
