import { EmptyState } from '@/components/states'
import { Page } from './page'

/** Holds the place of a screen until its part of Phase 4 is built. Parts D to F remove it. */
export function ComingPage({ title, children }: { title: string; children: string }) {
  return (
    <Page title={title}>
      <EmptyState title="This screen is not ready yet">{children}</EmptyState>
    </Page>
  )
}
