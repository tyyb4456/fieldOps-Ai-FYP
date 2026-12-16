import type { Role } from '@/features/identity/use-me'

/** The same in every area. Only the name of the page differs. */
export const conversationsPath = (area: Role) => `/${area}/conversations`
export const conversationPath = (area: Role, id: string) => `${conversationsPath(area)}/${id}`

/** Where in the chat this address is: in the list, in one chat, or somewhere else. */
export function chatPlace(area: Role, pathname: string): 'list' | 'chat' | null {
  const path = pathname.replace(/\/$/, '')
  if (path === conversationsPath(area)) return 'list'
  return path.startsWith(`${conversationsPath(area)}/`) ? 'chat' : null
}
