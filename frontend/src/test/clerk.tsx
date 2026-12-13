import type { ReactNode } from 'react'
import { useSyncExternalStore } from 'react'

/** A stand-in for `@clerk/react`. Tests never contact Clerk and need no key. */

interface Session {
  isLoaded: boolean
  userId: string | null
  email: string
  failed: boolean
}

const SIGNED_OUT: Session = { isLoaded: true, userId: null, email: '', failed: false }
let session = SIGNED_OUT
const listeners = new Set<() => void>()

export function setSession(next: Partial<Session>) {
  session = { ...SIGNED_OUT, ...next }
  for (const listener of listeners) listener()
}

const useSession = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => session,
  )

async function signOut(done?: () => void) {
  setSession({})
  done?.()
}

export function useAuth() {
  const { isLoaded, userId } = useSession()
  const getToken = async () => (userId ? `token-of-${userId}` : null)
  return { isLoaded, isSignedIn: isLoaded ? userId !== null : undefined, userId, getToken }
}

export function useClerk() {
  const { email } = useSession()
  return { signOut, user: email ? { primaryEmailAddress: { emailAddress: email } } : null }
}

export const ClerkProvider = ({ children }: { children: ReactNode }) => children
export const ClerkLoading = ({ children }: { children: ReactNode }) => {
  const { isLoaded, failed } = useSession()
  return isLoaded || failed ? null : children
}
export const ClerkFailed = ({ children }: { children: ReactNode }) =>
  useSession().failed ? children : null
export const SignIn = () => <div>Clerk sign-in form</div>
export const SignUp = () => <div>Clerk sign-up form</div>
export const UserButton = () => <button onClick={() => void signOut()}>User menu</button>
export const SignOutButton = ({ children }: { children: ReactNode }) => (
  <span onClick={() => void signOut()}>{children}</span>
)
