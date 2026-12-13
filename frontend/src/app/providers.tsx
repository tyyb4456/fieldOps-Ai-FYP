import type { ReactNode } from 'react'
import { ClerkProvider } from '@clerk/react'
import { shadcn } from '@clerk/ui/themes'
import { useNavigate } from 'react-router'

interface ProvidersProps {
  publishableKey: string
  children: ReactNode
}

export function Providers({ publishableKey, children }: ProvidersProps) {
  const navigate = useNavigate()
  return (
    <ClerkProvider
      publishableKey={publishableKey}
      appearance={{ theme: shadcn }}
      routerPush={(to: string) => navigate(to)}
      routerReplace={(to: string) => navigate(to, { replace: true })}
      signInUrl="/sign-in"
      // Accounts are by invitation only. Without one, this page says so.
      signUpUrl="/accept-invitation"
      signInFallbackRedirectUrl="/"
      signUpFallbackRedirectUrl="/"
      afterSignOutUrl="/sign-in"
    >
      {children}
    </ClerkProvider>
  )
}
