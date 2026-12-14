import { cn } from '@/lib/utils'

interface SegmentedFilterProps<Value extends string> {
  label: string
  value: Value
  options: readonly (readonly [value: Value, label: string])[]
  onChange: (value: Value) => void
}

/** A filter with two or three answers that are always visible. */
export function SegmentedFilter<Value extends string>({
  label,
  value: chosen,
  options,
  onChange,
}: SegmentedFilterProps<Value>) {
  return (
    <div role="group" aria-label={label} className="flex rounded-lg bg-muted p-1">
      {options.map(([value, name]) => (
        <button
          key={value}
          type="button"
          aria-pressed={chosen === value}
          onClick={() => onChange(value)}
          className={cn(
            'min-h-11 flex-1 rounded-md px-3 outline-none focus-visible:ring-3 focus-visible:ring-ring/50 md:min-h-9',
            chosen === value ? 'bg-background font-medium shadow-sm' : 'hover:bg-background/60',
          )}
        >
          {name}
        </button>
      ))}
    </div>
  )
}
