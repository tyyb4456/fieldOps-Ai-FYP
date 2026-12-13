import { BrowserRouter } from 'react-router'
import { Notice } from '@/components/layout/notice'
import { Providers } from './providers'
import { AppRoutes } from './router'

interface AppProps {
  publishableKey?: string
}

export function App({ publishableKey }: AppProps) {
  if (!publishableKey) {
    return (
      <Notice title="FieldOps AI is not configured" alert>
        <p>
          <code>VITE_CLERK_PUBLISHABLE_KEY</code> is missing. Add it to{' '}
          <code>frontend/.env.local</code> and start the app again.
        </p>
      </Notice>
    )
  }
  return (
    <BrowserRouter>
      <Providers publishableKey={publishableKey}>
        <AppRoutes />
      </Providers>
    </BrowserRouter>
  )
}
