import {
  ClipboardCheck,
  ClipboardList,
  House,
  LayoutDashboard,
  Settings2,
  UserRound,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import type { Role } from '@/features/identity/use-me'

interface NavigationItem {
  label: string
  to: string
  icon: LucideIcon
  /** Only this exact address is the page, not what is below it. */
  exact?: boolean
  /** Pages at another address that belong to it too. */
  below?: string
}

export function isCurrent({ to, exact, below }: Omit<NavigationItem, 'icon'>, pathname: string) {
  const path = pathname.replace(/\/$/, '')
  const isBelow = (parent: string) => path.startsWith(`${parent}/`)
  return path === to || (!exact && isBelow(to)) || (below !== undefined && isBelow(below))
}

export const areaPath = (role: Role) => `/${role}`

/**
 * One area for each role. Conversations, schedule, knowledge, and notifications follow with
 * the phases that build them (ADR 0007, decision 6).
 */
export const NAVIGATION: Record<Role, NavigationItem[]> = {
  customer: [
    { label: 'Home', to: '/customer', icon: House, exact: true },
    { label: 'Complaints', to: '/customer/complaints', icon: ClipboardList },
    { label: 'Profile', to: '/customer/profile', icon: UserRound },
  ],
  admin: [
    { label: 'Overview', to: '/admin', icon: LayoutDashboard, exact: true },
    { label: 'Reviews', to: '/admin/reviews', icon: ClipboardCheck },
    { label: 'Complaints', to: '/admin/complaints', icon: ClipboardList },
    { label: 'Setup', to: '/admin/setup', icon: Settings2 },
    { label: 'Profile', to: '/admin/profile', icon: UserRound },
  ],
  technician: [
    {
      label: 'My jobs',
      to: '/technician',
      icon: Wrench,
      exact: true,
      below: '/technician/jobs',
    },
    { label: 'Profile', to: '/technician/profile', icon: UserRound },
  ],
}
