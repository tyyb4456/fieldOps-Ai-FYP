import { createContext, useContext } from 'react'
import type { Me, Role } from './use-me'

export interface Session {
  me: Me
  organization: Me['organizations'][number]
  /** Starts over in the other organization, with nothing of this one left. */
  switchOrganization: (organizationId: string) => void
  /** The area that "/" opens. */
  lastArea: Role | null
  rememberArea: (area: Role) => void
}

export const SessionContext = createContext<Session | null>(null)

/** The signed-in person in the organization they work in. */
export function useSession(): Session {
  const session = useContext(SessionContext)
  if (!session) throw new Error('useSession is only for pages inside the session gate')
  return session
}
