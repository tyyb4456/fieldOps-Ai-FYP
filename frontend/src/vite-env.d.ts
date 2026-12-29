interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string
  readonly VITE_CLERK_PUBLISHABLE_KEY?: string
}

interface Window {
  /** Written by the server into /config.js. Everybody can read it, so it holds no secret. */
  fieldops?: { clerkPublishableKey?: string }
}
