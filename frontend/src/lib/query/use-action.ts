import { useRef } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/lib/api/errors'

/** The key of file contents. Kept here, so this file needs nothing from a feature. */
export const FILE_CONTENT = 'file-content'

/** Works without HTTPS too, unlike `crypto.randomUUID`. */
export function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

const files = new WeakMap<Blob, number>()
let fileCount = 0

/** A file has no text of its own, so two different ones would look like the same input. */
function describe(_name: string, value: unknown) {
  if (!(value instanceof Blob)) return value
  if (!files.has(value)) files.set(value, ++fileCount)
  return `file ${files.get(value)}`
}

/**
 * One change to the data. Use this for every POST, PUT and PATCH. Only a message in the chat goes
 * another way, because its answer is a stream (`features/conversations/chats.ts`).
 *
 * - The same input keeps its Idempotency-Key until an answer comes. When the connection broke,
 *   nobody knows whether the change was made, and the same key makes it safe to send it again.
 *   After an answer, or with other input, it is a new action with a new key. Each input keeps
 *   its own key, so files sent one after the other can each be tried again.
 * - Afterwards everything on the screen is loaded again, also when someone else was faster,
 *   except the content of files, which never changes.
 *   Forms keep what the person typed, because this only touches data from the server.
 */
export function useAction<Input, Result>(
  run: (input: Input, idempotencyKey: string) => Promise<Result>,
) {
  const queries = useQueryClient()
  // The key of each input that has had no answer yet.
  const open = useRef(new Map<string, string>())

  return useMutation<Result, ApiError, Input>({
    mutationFn: async (input) => {
      const text = JSON.stringify(input, describe) ?? ''
      const key = open.current.get(text) ?? newKey()
      open.current.set(text, key)
      const finish = () => {
        if (open.current.get(text) === key) open.current.delete(text)
      }
      try {
        const result = await run(input, key)
        finish()
        return result
      } catch (error) {
        if (!(error instanceof ApiError && error.isTemporary)) finish()
        throw error
      }
    },
    onSettled: async (_result, error) => {
      if (!error || error.isOutdated) {
        // The content of a saved file never changes. Loading it again costs a phone a lot.
        await queries.invalidateQueries({
          predicate: ({ queryKey }) => queryKey[0] !== FILE_CONTENT,
        })
      }
    },
  })
}
