import type { ReactNode } from 'react'
import { ClerkLoading, SignIn } from '@clerk/react'
import { SignInUnavailable } from '@/app/require-session'
import { LoadingPage } from '@/components/layout/notice'
import { EquipmentPicture } from '@/features/equipment/picture'

export function AuthPage({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-svh flex-col lg:grid lg:grid-cols-2">
      <Welcome />
      {/* What fills a whole page elsewhere has only its part of this one. */}
      <div className="flex flex-1 flex-col items-center justify-center px-4 py-8 [&_main]:min-h-0">
        <SignInUnavailable />
        <ClerkLoading>
          <LoadingPage />
        </ClerkLoading>
        {children}
      </div>
    </div>
  )
}

const EQUIPMENT = ['Air conditioner', 'Water pump', 'Generator', 'Fridge']

/** A strip on a phone, and half of the page where there is room. */
const Welcome = () => (
  <aside
    aria-label="FieldOps AI"
    className="flex flex-col justify-center gap-5 bg-strong p-6 text-strong-foreground max-lg:rounded-b-3xl lg:sticky lg:top-0 lg:h-svh lg:gap-10 lg:p-16"
  >
    <div className="grid grid-cols-4 gap-3 lg:max-w-md lg:grid-cols-2 lg:gap-5">
      {EQUIPMENT.map((type) => (
        <EquipmentPicture key={type} type={type} className="lg:rounded-3xl" />
      ))}
    </div>
    <p className="font-heading text-xl leading-tight font-semibold text-balance lg:text-4xl">
      From “it’s broken” to “it’s fixed”, step by step.
    </p>
  </aside>
)

/**
 * People join through an invitation (Doc 04 §5), so Clerk's "Sign up" link is hidden here.
 * This is only tidiness: the Clerk instance must also be set to invitation-only.
 */
const WITHOUT_SIGN_UP_LINK = { elements: { footerAction__signIn: { display: 'none' } } }

export function SignInForm({ path }: { path: string }) {
  return <SignIn routing="path" path={path} appearance={WITHOUT_SIGN_UP_LINK} />
}
