import { useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'

/** Permissions only decide what the UI shows: the backend checks again. */
export type Me = Schemas['Me']
export type Role = Schemas['Role']

export function useMe() {
  const api = useApi()
  return useQuery<Me, ApiError>({
    queryKey: ['me'],
    queryFn: ({ signal }) => send(api.GET('/api/v1/me', { signal })),
  })
}
