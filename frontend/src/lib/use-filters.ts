import { useSearchParams } from 'react-router'

/** Filters live in the address, so that "back" and "reload" keep them. Empty ones are left out. */
export function useFilters() {
  const [parameters, setParameters] = useSearchParams()
  const change = (values: Record<string, string>) =>
    setParameters(
      () => {
        // Not from the last render: a search waits for a pause in typing, and another filter
        // can change in the meantime.
        const next = new URLSearchParams(window.location.search)
        for (const [name, value] of Object.entries(values)) {
          if (value) next.set(name, value)
          else next.delete(name)
        }
        return next
      },
      { replace: true },
    )
  return [parameters, change] as const
}

/** What the address says, if it is one of the known values. */
export const oneOf = <Value extends string>(text: string | null, values: readonly Value[]) =>
  values.find((value) => value === text)
