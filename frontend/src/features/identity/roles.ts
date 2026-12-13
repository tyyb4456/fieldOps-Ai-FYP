import type { Role } from './use-me'

export const ROLE_NAMES: Record<Role, string> = {
  admin: 'Admin',
  technician: 'Technician',
  customer: 'Customer',
}

/** Staff work comes first for a person with several roles. */
const ORDER: Role[] = ['admin', 'technician', 'customer']

export const inOrder = (roles: Role[]) => ORDER.filter((role) => roles.includes(role))

export const roleNames = (roles: Role[]) =>
  inOrder(roles)
    .map((role) => ROLE_NAMES[role])
    .join(', ')
