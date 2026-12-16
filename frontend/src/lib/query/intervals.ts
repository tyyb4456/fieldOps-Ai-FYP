/** In milliseconds. Pages in the background are not loaded again. */

/** For lists and records that other people change all the time. */
export const QUEUE_INTERVAL = 30_000
/** While the workflow takes its next step, which needs some seconds. */
export const BACKGROUND_INTERVAL = 3_000
/** For the open chat: another tab or device may have written in it. */
export const CHAT_INTERVAL = 10_000
