import type { components } from './schema'

export type ErrorDetails = components['schemas']['ErrorDetails']

/** Every failed request, with the stable code of Doc 09 §6. Status 0: no usable answer came. */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null
  readonly details: ErrorDetails

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    details: ErrorDetails = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
  }

  /** Trying again can help: a problem with the connection or the server, not a refusal. */
  get isTemporary() {
    return (
      this.status === 0 ||
      this.status >= 500 ||
      this.code === 'OPERATION_IN_PROGRESS' ||
      this.isTooMany
    )
  }

  /** Too much in a short time. Trying again at once does not help, but it does later. */
  get isTooMany() {
    return this.status === 429
  }

  /** What the screen shows is no longer true, so it must be loaded again. */
  get isOutdated() {
    return this.status === 404 || this.status === 409
  }
}

const MESSAGES: Record<string, string> = {
  NETWORK_ERROR: 'The server could not be reached. Check your connection and try again.',
  STALE_VERSION:
    'Someone else changed this in the meantime. You now see the latest state. Check it, and send yours again if it still fits.',
  CHAT_UNAVAILABLE: 'The chat is not available now. Try again later.',
  OPERATION_IN_PROGRESS: 'This is still being saved. Try again in a moment.',
  VERY_BUSY: 'Many people are using the app right now. Try again in a moment.',
}

const STATE_CONFLICTS = new Set([
  'INVALID_STATE_TRANSITION',
  'COMPLAINT_STATE_CONFLICT',
  'WORK_ORDER_STATE_CONFLICT',
  'REVIEW_NOT_PENDING',
  'INFORMATION_REQUEST_NOT_OPEN',
  'PREPARED_ACTION_NOT_OPEN',
  'INVITATION_NOT_OPEN',
  'EMAIL_NOT_FAILED',
])

/** The text for a person. The backend's own messages are safe to show (Doc 09 §7). */
export function messageOf(error: ApiError): string {
  const known = MESSAGES[error.code]
  if (known) return known
  if (STATE_CONFLICTS.has(error.code)) return `${error.message} You now see the latest state.`
  const { remaining } = error.details
  // The backend's text says when to try again.
  if (error.isTooMany && remaining) {
    return `${error.message} ${remaining} more ${remaining === 1 ? 'is' : 'are'} possible now.`
  }
  if (error.status === 0 || error.status >= 500) {
    return 'This is a problem on our side. Try again in a moment.'
  }
  return error.message
}
