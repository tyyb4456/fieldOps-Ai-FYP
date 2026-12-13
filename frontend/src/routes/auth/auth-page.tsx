import type { ReactNode } from 'react'
import { ClerkLoading, SignIn } from '@clerk/react'
import { SignInUnavailable } from '@/app/require-session'
import { LoadingPage } from '@/components/layout/notice'

export function AuthPage({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-svh flex-col items-center justify-center px-4">
      <SignInUnavailable />
      <ClerkLoading>
        <LoadingPage />
      </ClerkLoading>
      {children}
    </div>
  )
}

/**
 * People join through an invitation (Doc 04 §5), so Clerk's "Sign up" link is hidden here.
 * This is only tidiness: the Clerk instance must also be set to invitation-only.
 */
const WITHOUT_SIGN_UP_LINK = { elements: { footerAction__signIn: { display: 'none' } } }

export function SignInForm({ path }: { path: string }) {
  return <SignIn routing="path" path={path} appearance={WITHOUT_SIGN_UP_LINK} />
}
