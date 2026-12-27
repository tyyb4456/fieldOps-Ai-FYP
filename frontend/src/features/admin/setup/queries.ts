import { useQuery } from '@tanstack/react-query'
import { useSession } from '@/features/identity/session'
import { useApi } from '@/lib/api/api-context'
import { send, type Api, type Schemas } from '@/lib/api/client'
import type { ApiError } from '@/lib/api/errors'
import type { operations } from '@/lib/api/schema'
import { BACKGROUND_INTERVAL } from '@/lib/query/intervals'
import { BIGGEST_PAGE, useAll } from '@/lib/query/use-all'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

type Query<Name extends keyof operations> = NonNullable<operations[Name]['parameters']['query']>
type Saved = Schemas['SetupSaved']

/** The keys start with this, so nothing here mixes with the other lists. */
const key = (...parts: unknown[]) => ['setup', ...parts]
const header = (idempotencyKey: string) => ({ 'Idempotency-Key': idempotencyKey })

/** Reading and changing are two permissions. The backend checks them again. */
export const useMayEdit = () => useSession().me.permissions.includes('setup:manage')

export function useSetupStatus() {
  const api = useApi()
  return useQuery<Schemas['SetupStatusOut'], ApiError>({
    queryKey: key('status'),
    queryFn: ({ signal }) => send(api.GET('/api/v1/admin/setup/status', { signal })),
  })
}

// --- Invitations ----------------------------------------------------------------------------

export type Invitation = Schemas['InvitationOut']

/** A worker sends the emails. As long as one is on its way, the screen looks again by itself. */
const whileSending = (invitations: (Invitation | null | undefined)[]) =>
  invitations.some((one) => one?.status === 'pending_send') && BACKGROUND_INTERVAL

export function useInvitations(filter: Query<'list_invitations'>) {
  const api = useApi()
  return usePages<Invitation>(
    key('invitations', filter),
    (cursor, signal) =>
      send(
        api.GET('/api/v1/admin/invitations', { params: { query: { ...filter, cursor } }, signal }),
      ),
    { refreshAfter: whileSending },
  )
}

export function useInvite() {
  const api = useApi()
  return useAction((body: Schemas['InviteBody'], idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/invitations', { params: { header: header(idempotencyKey) }, body }),
    ),
  )
}

/** The input is the ID of the invitation. */
export function useResendInvitation() {
  const api = useApi()
  return useAction((id: string, idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/invitations/{invitation_id}/resend', {
        params: { path: { invitation_id: id }, header: header(idempotencyKey) },
      }),
    ),
  )
}

export function useRevokeInvitation() {
  const api = useApi()
  return useAction((id: string, idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/invitations/{invitation_id}/revoke', {
        params: { path: { invitation_id: id }, header: header(idempotencyKey) },
      }),
    ),
  )
}

// --- Emails about notifications -------------------------------------------------------------

export type FailedEmail = Schemas['FailedEmailOut']

/** The newest first. */
export function useFailedEmails() {
  const api = useApi()
  return usePages<FailedEmail>(key('emails', 'failed'), (cursor, signal) =>
    send(api.GET('/api/v1/admin/emails/failed', { params: { query: { cursor } }, signal })),
  )
}

/** The input is the ID of the email. */
export function useSendEmailAgain() {
  const api = useApi()
  return useAction((id: string, idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/emails/{email_id}/send-again', {
        params: { path: { email_id: id }, header: header(idempotencyKey) },
      }),
    ),
  )
}

// --- Skills, regions, and types of equipment ------------------------------------------------

export type CatalogKind = 'skills' | 'regions' | 'asset-types'

/** Only skills have a description, and only types of equipment have skills. */
export type CatalogEntry = Schemas['RegionOut'] & {
  description?: string | null
  skills?: Schemas['NeededSkillOut'][]
}

interface CatalogPage {
  items: CatalogEntry[]
  next_cursor: string | null
}

interface CatalogQuery {
  q?: string
  active?: boolean
  cursor?: string
  limit?: number
}

const LIST: Record<
  CatalogKind,
  (api: Api, query: CatalogQuery, signal: AbortSignal) => Promise<CatalogPage>
> = {
  skills: (api, query, signal) =>
    send(api.GET('/api/v1/admin/skills', { params: { query }, signal })),
  regions: (api, query, signal) =>
    send(api.GET('/api/v1/admin/regions', { params: { query }, signal })),
  'asset-types': (api, query, signal) =>
    send(api.GET('/api/v1/admin/asset-types', { params: { query }, signal })),
}

export function useCatalog(kind: CatalogKind, filter: Omit<CatalogQuery, 'cursor' | 'limit'>) {
  const api = useApi()
  return usePages<CatalogEntry>(key(kind, filter), (cursor, signal) =>
    LIST[kind](api, { ...filter, cursor }, signal),
  )
}

/** For choices in forms and filters: all of them, also those that are switched off. */
export function useWholeCatalog(kind: CatalogKind) {
  const api = useApi()
  return useAll<CatalogEntry>(key(kind, 'all'), (cursor, signal) =>
    LIST[kind](api, { cursor, limit: BIGGEST_PAGE }, signal),
  )
}

/** As it is saved now. There is no address for one entry, so the list is searched for its code. */
export function useLatestEntry(kind: CatalogKind, { id, code }: CatalogEntry, enabled: boolean) {
  const api = useApi()
  const query = useAll<CatalogEntry>(
    key(kind, 'one', id),
    (cursor, signal) => LIST[kind](api, { q: code, cursor, limit: BIGGEST_PAGE }, signal),
    { enabled },
  )
  return enabled ? query.data?.find((entry) => entry.id === id) : undefined
}

export type NewEntry = Schemas['SkillCreate']

export function useAddEntry(kind: CatalogKind) {
  const api = useApi()
  return useAction((body: NewEntry, idempotencyKey): Promise<Saved> => {
    const params = { header: header(idempotencyKey) }
    switch (kind) {
      case 'skills':
        return send(api.POST('/api/v1/admin/skills', { params, body }))
      case 'regions':
        return send(api.POST('/api/v1/admin/regions', { params, body }))
      case 'asset-types':
        return send(api.POST('/api/v1/admin/asset-types', { params, body }))
    }
  })
}

export function useChangeEntry(kind: CatalogKind, id: string) {
  const api = useApi()
  return useAction((body: Schemas['SkillUpdate'], idempotencyKey): Promise<Saved> => {
    const headers = header(idempotencyKey)
    switch (kind) {
      case 'skills':
        return send(
          api.PATCH('/api/v1/admin/skills/{skill_id}', {
            params: { path: { skill_id: id } },
            headers,
            body,
          }),
        )
      case 'regions':
        return send(
          api.PATCH('/api/v1/admin/regions/{region_id}', {
            params: { path: { region_id: id } },
            headers,
            body,
          }),
        )
      case 'asset-types':
        return send(
          api.PATCH('/api/v1/admin/asset-types/{asset_type_id}', {
            params: { path: { asset_type_id: id } },
            headers,
            body,
          }),
        )
    }
  })
}

export function useSetEntrySkills(assetTypeId: string) {
  const api = useApi()
  return useAction((body: Schemas['AssetTypeSkillsUpdate'], idempotencyKey) =>
    send(
      api.PUT('/api/v1/admin/asset-types/{asset_type_id}/skills', {
        params: { path: { asset_type_id: assetTypeId } },
        headers: header(idempotencyKey),
        body,
      }),
    ),
  )
}

// --- Technicians ----------------------------------------------------------------------------

export type Technician = Schemas['TechnicianDetailsOut']
export type ListedTechnician = Schemas['TechnicianOut']

export function useTechnicians(filter: Query<'list_technicians'>) {
  const api = useApi()
  return usePages<ListedTechnician>(key('technicians', filter), (cursor, signal) =>
    send(
      api.GET('/api/v1/admin/technicians', { params: { query: { ...filter, cursor } }, signal }),
    ),
  )
}

export function useTechnician(id: string) {
  const api = useApi()
  return useQuery<Technician, ApiError>({
    queryKey: key('technician', id),
    refetchInterval: ({ state }) => whileSending([state.data?.invitation]),
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/admin/technicians/{technician_id}', {
          params: { path: { technician_id: id } },
          signal,
        }),
      ),
  })
}

export function useAddTechnician() {
  const api = useApi()
  return useAction((body: Schemas['TechnicianCreate'], idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/technicians', { params: { header: header(idempotencyKey) }, body }),
    ),
  )
}

const ofTechnician = (id: string, idempotencyKey: string) => ({
  params: { path: { technician_id: id } },
  headers: header(idempotencyKey),
})

export function useChangeTechnician(id: string) {
  const api = useApi()
  return useAction((body: Schemas['TechnicianUpdate'], idempotencyKey) =>
    send(
      api.PATCH('/api/v1/admin/technicians/{technician_id}', {
        ...ofTechnician(id, idempotencyKey),
        body,
      }),
    ),
  )
}

export function useSetTechnicianSkills(id: string) {
  const api = useApi()
  return useAction((body: Schemas['TechnicianSkillsUpdate'], idempotencyKey) =>
    send(
      api.PUT('/api/v1/admin/technicians/{technician_id}/skills', {
        ...ofTechnician(id, idempotencyKey),
        body,
      }),
    ),
  )
}

export function useSetTechnicianRegions(id: string) {
  const api = useApi()
  return useAction((body: Schemas['TechnicianRegionsUpdate'], idempotencyKey) =>
    send(
      api.PUT('/api/v1/admin/technicians/{technician_id}/regions', {
        ...ofTechnician(id, idempotencyKey),
        body,
      }),
    ),
  )
}

export function useSetWorkHours(id: string) {
  const api = useApi()
  return useAction((body: Schemas['TechnicianWorkHoursUpdate'], idempotencyKey) =>
    send(
      api.PUT('/api/v1/admin/technicians/{technician_id}/work-hours', {
        ...ofTechnician(id, idempotencyKey),
        body,
      }),
    ),
  )
}

// --- Customers, contacts, and equipment -----------------------------------------------------

export type Customer = Schemas['CustomerOut']
export type Contact = Schemas['ContactOut']
export type Asset = Schemas['AssetOut']

export function useCustomers(filter: Query<'list_customers'>) {
  const api = useApi()
  return usePages<Customer>(key('customers', filter), (cursor, signal) =>
    send(api.GET('/api/v1/admin/customers', { params: { query: { ...filter, cursor } }, signal })),
  )
}

export function useCustomer(id: string, options: { enabled?: boolean } = {}) {
  const api = useApi()
  return useQuery<Customer, ApiError>({
    queryKey: key('customer', id),
    ...options,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/admin/customers/{customer_id}', {
          params: { path: { customer_id: id } },
          signal,
        }),
      ),
  })
}

export function useAddCustomer() {
  const api = useApi()
  return useAction((body: Schemas['CustomerCreate'], idempotencyKey) =>
    send(api.POST('/api/v1/admin/customers', { params: { header: header(idempotencyKey) }, body })),
  )
}

export function useChangeCustomer(id: string) {
  const api = useApi()
  return useAction((body: Schemas['CustomerUpdate'], idempotencyKey) =>
    send(
      api.PATCH('/api/v1/admin/customers/{customer_id}', {
        params: { path: { customer_id: id } },
        headers: header(idempotencyKey),
        body,
      }),
    ),
  )
}

export function useContacts(customerId: string) {
  const api = useApi()
  return usePages<Contact>(
    key('contacts', customerId),
    (cursor, signal) =>
      send(
        api.GET('/api/v1/admin/customers/{customer_id}/contacts', {
          params: { path: { customer_id: customerId }, query: { cursor } },
          signal,
        }),
      ),
    { refreshAfter: (contacts) => whileSending(contacts.map(({ invitation }) => invitation)) },
  )
}

export function useAddContact(customerId: string) {
  const api = useApi()
  return useAction((body: Schemas['ContactCreate'], idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/customers/{customer_id}/contacts', {
        params: { path: { customer_id: customerId }, header: header(idempotencyKey) },
        body,
      }),
    ),
  )
}

export function useChangeContact(customerId: string, userId: string) {
  const api = useApi()
  return useAction((body: Schemas['ContactUpdate'], idempotencyKey) =>
    send(
      api.PATCH('/api/v1/admin/customers/{customer_id}/contacts/{user_id}', {
        params: { path: { customer_id: customerId, user_id: userId } },
        headers: header(idempotencyKey),
        body,
      }),
    ),
  )
}

export function useAssets(filter: Query<'list_assets'>) {
  const api = useApi()
  return usePages<Asset>(key('assets', filter), (cursor, signal) =>
    send(api.GET('/api/v1/admin/assets', { params: { query: { ...filter, cursor } }, signal })),
  )
}

export function useAsset(id: string) {
  const api = useApi()
  return useQuery<Asset, ApiError>({
    queryKey: key('asset', id),
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/admin/assets/{asset_id}', { params: { path: { asset_id: id } }, signal }),
      ),
  })
}

export function useAddAsset() {
  const api = useApi()
  return useAction((body: Schemas['AssetCreate'], idempotencyKey) =>
    send(api.POST('/api/v1/admin/assets', { params: { header: header(idempotencyKey) }, body })),
  )
}

export function useChangeAsset(id: string) {
  const api = useApi()
  return useAction((body: Schemas['AssetUpdate'], idempotencyKey) =>
    send(
      api.PATCH('/api/v1/admin/assets/{asset_id}', {
        params: { path: { asset_id: id } },
        headers: header(idempotencyKey),
        body,
      }),
    ),
  )
}
