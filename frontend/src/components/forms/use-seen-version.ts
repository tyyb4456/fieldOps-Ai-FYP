import { useState } from 'react'
import type { ApiError } from '@/lib/api/errors'

/**
 * The version that this form was opened with. Pages load again by themselves, so a form must
 * not take a newer version silently: it would overwrite a change that the person never saw.
 *
 * After a conflict, `hasChanged` is true, and the form shows the latest state. Then the person
 * has seen it, and sending again uses its version.
 */
export function useSeenVersion(version: number) {
  const [seen, setSeen] = useState({ version, hasChanged: false })
  const onError = (error: ApiError) => {
    const latest = error.details.current_version
    if (error.code === 'STALE_VERSION' && latest) setSeen({ version: latest, hasChanged: true })
    // The form shows the error itself.
    return false
  }
  return { ...seen, onError }
}
