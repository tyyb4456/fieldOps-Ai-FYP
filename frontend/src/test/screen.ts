const listeners = new Set<() => void>()

/** The width of the made-up screen: a phone, or a desktop. */
export function setWide(wide: boolean) {
  window.matchMedia = (media) =>
    ({
      media,
      matches: wide && /min-width|pointer: fine/.test(media),
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
      // Sonner still uses the old names.
      addListener: () => {},
      removeListener: () => {},
    }) as unknown as MediaQueryList
  for (const listener of [...listeners]) listener()
}
