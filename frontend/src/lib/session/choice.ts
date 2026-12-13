/**
 * What the person chose, for this browser tab only (ADR 0007, decision 16): the organization,
 * and the area they used last. Only IDs, no data. The backend checks the organization with
 * every request.
 */

import type { Role } from '@/features/identity/use-me'

const STORAGE = 'fieldops.choice'

export interface Choice {
  organizationId: string | null
  area: Role | null
}

const NOTHING: Choice = { organizationId: null, area: null }

/** Nothing if it belongs to someone else. */
export function readChoice(userId: string): Choice {
  try {
    const saved = JSON.parse(sessionStorage.getItem(STORAGE) ?? 'null') as
      (Choice & { userId: string }) | null
    if (saved?.userId !== userId) return NOTHING
    return { organizationId: saved.organizationId ?? null, area: saved.area ?? null }
  } catch {
    return NOTHING
  }
}

export function saveChoice(userId: string, change: Partial<Choice>) {
  const next = { ...readChoice(userId), ...change, userId }
  try {
    sessionStorage.setItem(STORAGE, JSON.stringify(next))
  } catch {
    // Without storage the choice only lasts until the page is loaded again.
  }
}

export function forgetChoice() {
  try {
    sessionStorage.removeItem(STORAGE)
  } catch {
    // There was nothing to forget.
  }
}
