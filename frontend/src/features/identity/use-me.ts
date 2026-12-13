import { useAuth } from '@clerk/react'
import { useQuery } from '@tanstack/react-query'
import { ApiError, apiGet } from '@/lib/api/client'

export type Role = 'customer' | 'technician' | 'admin'

/** `GET /api/v1/me`. Permissions only decide what the UI shows: the backend checks again. */
export interface Me {
  user: { id: string; display_name: string; email: string }
  organizations: { id: string; name: string; roles: Role[] }[]
  active_organization_id: string | null
  roles: Role[]
  permissions: string[]
  customer_accounts: { id: string; name: string }[]
  technician_profile_id: string | null
}

const MAX_RETRIES = 2

export function useMe(organizationId: string | null) {
  const { getToken } = useAuth()
  return useQuery<Me, ApiError>({
    queryKey: ['me', organizationId],
    queryFn: ({ signal }) => apiGet<Me>('/v1/me', { getToken, organizationId, signal }),
    // A refusal stays a refusal. Only network and server problems are worth another try.
    retry: (failures, error) =>
      failures < MAX_RETRIES && !(error.status >= 400 && error.status < 500),
  })
}
