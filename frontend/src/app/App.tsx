import { Button } from '@/components/ui/button'

/**
 * Phase 0 placeholder. Phase 4 replaces this with the router, Clerk session,
 * and role-aware shells (Doc 10 §6).
 */
export function App() {
  return (
    <main className="flex min-h-svh flex-col items-center justify-center gap-6 p-6 text-center">
      <div className="space-y-2">
        <h1 className="text-3xl font-semibold tracking-tight">FieldOps AI</h1>
        <p className="text-muted-foreground">
          Chat-first field-service coordination. Development build.
        </p>
      </div>
      <Button asChild>
        <a href="/health/live">Check API health</a>
      </Button>
    </main>
  )
}
