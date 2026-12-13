import { Component, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'

interface Props {
  children: ReactNode
}

/** For faults in the app itself, and for a page whose code could not be loaded. */
export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  override state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  override render() {
    if (!this.state.failed) return this.props.children
    return (
      <div role="alert" className="flex flex-col items-start gap-4 p-6">
        <h1 className="text-2xl font-semibold tracking-tight">This page stopped working</h1>
        <p className="max-w-prose text-muted-foreground">
          Load it again. If that does not help, your connection may be down, or there is a fault on
          our side.
        </p>
        <Button onClick={() => window.location.reload()}>Load again</Button>
      </div>
    )
  }
}
