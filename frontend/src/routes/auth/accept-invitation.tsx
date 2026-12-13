import { useState } from 'react'
import { SignUp, useAuth, useClerk } from '@clerk/react'
import { Link, useLocation, useSearchParams } from 'react-router'
import { Notice } from '@/components/layout/notice'
import { Button } from '@/components/ui/button'
import { AuthPage, SignInForm } from './auth-page'

const PATH = '/accept-invitation'

type Step = 'sign-up' | 'sign-in' | 'already-accepted' | 'no-invitation'

/** Clerk adds the ticket and the status to the link in the email. */
function firstStep(search: URLSearchParams, pathname: string): Step {
  const status = search.get('__clerk_status')
  if (status === 'complete') return 'already-accepted'
  if (status === 'sign_in') return 'sign-in'
  if (search.has('__clerk_ticket')) return 'sign-up'
  // A later step of the sign-up form, such as /accept-invitation/continue.
  return pathname.replace(/\/$/, '') === PATH ? 'no-invitation' : 'sign-up'
}

export function AcceptInvitationRoute() {
  const { isLoaded, isSignedIn } = useAuth()
  return (
    <AuthPage>{isLoaded && <AcceptInvitation signedInBefore={Boolean(isSignedIn)} />}</AuthPage>
  )
}

/**
 * Both values are read once, when the page opens. Clerk removes the ticket from the address
 * after using it, and the person becomes signed in on this page.
 */
function AcceptInvitation({ signedInBefore }: { signedInBefore: boolean }) {
  const [search] = useSearchParams()
  const { pathname } = useLocation()
  const { signOut, user } = useClerk()
  const [step] = useState(() => firstStep(search, pathname))
  const [otherAccount, setOtherAccount] = useState(signedInBefore)

  if (otherAccount) {
    return (
      <Notice title="You are already signed in">
        <p>
          You are signed in as {user?.primaryEmailAddress?.emailAddress ?? 'another person'}. If the
          invitation is for this address, continue. If it is for another one, sign out first.
        </p>
        <div className="flex flex-wrap justify-center gap-2">
          <Button asChild>
            <Link to="/">Continue</Link>
          </Button>
          <Button variant="outline" onClick={() => void signOut(() => setOtherAccount(false))}>
            Sign out
          </Button>
        </div>
      </Notice>
    )
  }

  switch (step) {
    case 'sign-up':
      return <SignUp routing="path" path={PATH} signInUrl="/sign-in" />
    case 'sign-in':
      return <SignInForm path={PATH} />
    case 'already-accepted':
      return (
        <Notice title="This invitation was already accepted">
          <p>Sign in with the email address that was invited.</p>
          <SignInLink />
        </Notice>
      )
    case 'no-invitation':
      return (
        <Notice title="You need an invitation">
          <p>
            FieldOps AI accounts are created by invitation. Open the link in your invitation email,
            or ask your administrator to invite you.
          </p>
          <SignInLink />
        </Notice>
      )
  }
}

function SignInLink() {
  return (
    <Button asChild>
      <Link to="/sign-in">Go to sign-in</Link>
    </Button>
  )
}
