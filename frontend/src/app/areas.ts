import {
  ClipboardCheck,
  ClipboardList,
  House,
  LayoutDashboard,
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
    { label: 'Profile', to: '/admin/profile', icon: UserRound },
  ],
  technician: [
    { label: 'My jobs', to: '/technician', icon: Wrench, exact: true },
    { label: 'Profile', to: '/technician/profile', icon: UserRound },
  ],
}
