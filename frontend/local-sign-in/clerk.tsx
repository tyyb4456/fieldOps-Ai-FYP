import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { useNavigate } from 'react-router'

/**
 * Stands in for `@clerk/react` with `npm run dev:local`: choose a demo person, no password.
 * Only `vite.local.config.ts` uses it. The backend still checks a real signed token.
 */

interface Person {
  id: string
  name: string
  email: string
  about: string
}

const STORAGE = 'local-sign-in'
const listeners = new Set<() => void>()
let stored = sessionStorage.getItem(STORAGE)

function setPerson(person: Person | null) {
  stored = person && JSON.stringify(person)
  if (stored) sessionStorage.setItem(STORAGE, stored)
  else sessionStorage.removeItem(STORAGE)
  for (const listener of listeners) listener()
}

function usePerson(): Person | null {
  const text = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => stored,
  )
  return text ? (JSON.parse(text) as Person) : null
}

/** A new one for every request, as short-lived as a real one. */
async function getToken(): Promise<string | null> {
  if (!stored) return null
  const response = await fetch('/local-sign-in/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ person_id: (JSON.parse(stored) as Person).id }),
  })
  return ((await response.json()) as { token?: string }).token ?? null
}

async function signOut(done?: () => void) {
  setPerson(null)
  done?.()
}

export function useAuth() {
  const person = usePerson()
  return { isLoaded: true, isSignedIn: person !== null, userId: person?.id ?? null, getToken }
}

export function useClerk() {
  const person = usePerson()
  return {
    signOut,
    user: person && { fullName: person.name, primaryEmailAddress: { emailAddress: person.email } },
  }
}

export const ClerkProvider = ({ children }: { children: ReactNode }) => children
export const ClerkLoading = () => null
export const ClerkFailed = () => null

/** Like Clerk: the page that somebody wanted to open before they signed in, only of this app. */
function wantedPage() {
  const wanted = new URLSearchParams(window.location.search).get('redirect_url')
  if (!wanted) return '/'
  const { origin, pathname, search } = new URL(wanted, window.location.origin)
  return origin === window.location.origin ? pathname + search : '/'
}

export function SignIn() {
  const navigate = useNavigate()
  const [people, setPeople] = useState<Person[] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    fetch('/local-sign-in/people')
      .then((response) => response.json())
      .then(setPeople)
      .catch(() => setFailed(true))
  }, [])

  return (
    <main className="mx-auto flex w-full max-w-md flex-col gap-4 p-4">
      <h1 className="text-xl font-semibold">Local sign-in</h1>
      <p className="text-sm text-muted-foreground">Demo people, without Clerk. Choose one.</p>
      {failed && (
        <p role="alert">
          The local backend does not answer. Start <code>python -m devtools.try_it</code>.
        </p>
      )}
      <ul className="flex flex-col gap-2">
        {people?.map((person) => (
          <li key={person.id}>
            <button
              className="flex min-h-11 w-full flex-col rounded-lg border p-3 text-left hover:bg-muted"
              onClick={() => {
                setPerson(person)
                void navigate(wantedPage(), { replace: true })
              }}
            >
              <span className="font-medium">{person.name}</span>
              <span className="text-sm text-muted-foreground">{person.about}</span>
            </button>
          </li>
        ))}
      </ul>
    </main>
  )
}

export const SignUp = () => (
  <p>Here, nobody needs the link of an invitation. Invited people are on the sign-in page.</p>
)

export const SignOutButton = ({ children }: { children: ReactNode }) => (
  <span className="contents" onClick={() => void signOut()}>
    {children}
  </span>
)
