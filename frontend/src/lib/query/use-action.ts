import { useRef } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '@/lib/api/errors'

interface Attempt {
  input: string
  key: string
}

/** Works without HTTPS too, unlike `crypto.randomUUID`. */
function newKey() {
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
 * One change to the data. Use this for every POST, PUT and PATCH.
 *
 * - The same input keeps its Idempotency-Key until an answer comes. When the connection broke,
 *   nobody knows whether the change was made, and the same key makes it safe to send it again.
 *   After an answer, or with other input, it is a new action with a new key.
 * - Afterwards everything on the screen is loaded again, also when someone else was faster.
 *   Forms keep what the person typed, because this only touches data from the server.
 */
export function useAction<Input, Result>(
  run: (input: Input, idempotencyKey: string) => Promise<Result>,
) {
  const queries = useQueryClient()
  const open = useRef<Attempt | null>(null)

  return useMutation<Result, ApiError, Input>({
    mutationFn: async (input) => {
      const text = JSON.stringify(input, describe) ?? ''
      const attempt = open.current?.input === text ? open.current : { input: text, key: newKey() }
      open.current = attempt
      const finish = () => {
        if (open.current === attempt) open.current = null
      }
      try {
        const result = await run(input, attempt.key)
        finish()
        return result
      } catch (error) {
        if (!(error instanceof ApiError && error.isTemporary)) finish()
        throw error
      }
    },
    onSettled: async (_result, error) => {
      if (!error || error.isOutdated) await queries.invalidateQueries()
    },
  })
}
