/** The width of the made-up screen: a phone, or a desktop. */
export function setWide(wide: boolean) {
  window.matchMedia = (media) =>
    ({
      media,
      matches: wide && media.includes('min-width'),
      addEventListener: () => {},
      removeEventListener: () => {},
      // Sonner still uses the old names.
      addListener: () => {},
      removeListener: () => {},
    }) as unknown as MediaQueryList
}
