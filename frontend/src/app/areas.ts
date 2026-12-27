import {
  BookOpen,
  ClipboardCheck,
  ClipboardList,
  House,
  LayoutDashboard,
  MessagesSquare,
  Settings2,
  UserRound,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import { conversationsPath } from '@/features/conversations/paths'
import { PAGE_NAMES } from '@/features/conversations/words'
import type { Role } from '@/features/identity/use-me'

interface NavigationItem {
  label: string
  to: string
  icon: LucideIcon
  /** Only this exact address is the page, not what is below it. */
  exact?: boolean
  /** Pages at another address that belong to it too. */
  below?: string
  /** Only while somebody answers in the chat. */
  needsChat?: boolean
  /** On a phone, it is in the bar on top: there is no room for more at the bottom. */
  onTop?: boolean
}

const chats = (area: Role): NavigationItem => ({
  label: PAGE_NAMES[area],
  to: conversationsPath(area),
  icon: MessagesSquare,
  needsChat: true,
})

export function isCurrent(
  { to, exact, below }: Pick<NavigationItem, 'to' | 'exact' | 'below'>,
  pathname: string,
) {
  const path = pathname.replace(/\/$/, '')
  const isBelow = (parent: string) => path.startsWith(`${parent}/`)
  return path === to || (!exact && isBelow(to)) || (below !== undefined && isBelow(below))
}

export const areaPath = (role: Role) => `/${role}`

/**
 * One area for each role (ADR 0007, decision 6). Notifications are not here: the bell is always
 * on top, because it is for all roles of a person.
 */
export const NAVIGATION: Record<Role, NavigationItem[]> = {
  customer: [
    { label: 'Home', to: '/customer', icon: House, exact: true },
    chats('customer'),
    { label: 'Complaints', to: '/customer/complaints', icon: ClipboardList },
    { label: 'Profile', to: '/customer/profile', icon: UserRound },
  ],
  admin: [
    { label: 'Overview', to: '/admin', icon: LayoutDashboard, exact: true },
    { label: 'Reviews', to: '/admin/reviews', icon: ClipboardCheck },
    { label: 'Complaints', to: '/admin/complaints', icon: ClipboardList },
    chats('admin'),
    { label: 'Setup', to: '/admin/setup', icon: Settings2 },
    { label: 'Knowledge', to: '/admin/knowledge', icon: BookOpen, onTop: true },
    { label: 'Profile', to: '/admin/profile', icon: UserRound, onTop: true },
  ],
  technician: [
    {
      label: 'My jobs',
      to: '/technician',
      icon: Wrench,
      exact: true,
      below: '/technician/jobs',
    },
    chats('technician'),
    { label: 'Knowledge', to: '/technician/knowledge', icon: BookOpen },
    { label: 'Profile', to: '/technician/profile', icon: UserRound },
  ],
}
