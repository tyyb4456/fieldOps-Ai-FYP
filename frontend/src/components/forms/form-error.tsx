import type { ReactNode } from 'react'

/** What went wrong with the form as a whole. Problems of one field are beside that field. */
export function FormError({ children }: { children: ReactNode }) {
  if (!children) return null
  return (
    <div
      role="alert"
      className="rounded-lg border border-destructive/40 bg-destructive/5 px-4 py-3 text-destructive"
    >
      {children}
    </div>
  )
}
