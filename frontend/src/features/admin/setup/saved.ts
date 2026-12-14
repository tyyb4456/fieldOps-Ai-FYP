import { toast } from 'sonner'
import type { Schemas } from '@/lib/api/client'
import { savedWith } from './words'

/** Says that it worked. A warning of the backend stays until the person closes it. */
export function tellSaved(result: Schemas['SetupSaved'], text: string) {
  toast.success(result.change === 'unchanged' ? 'Nothing was changed.' : text)
  for (const warning of savedWith(result)) {
    toast.warning(warning, { duration: Infinity, closeButton: true })
  }
}
