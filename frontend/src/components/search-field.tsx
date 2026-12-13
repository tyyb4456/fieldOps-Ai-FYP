import { useEffect, useId, useRef, useState } from 'react'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const PAUSE = 300
/** As the API allows it. */
const MAX_LENGTH = 100

interface SearchFieldProps {
  label: string
  value: string
  onChange: (text: string) => void
}

/** Searches after a short pause in typing. */
export function SearchField({ label, value, onChange }: SearchFieldProps) {
  const id = useId()
  const [text, setText] = useState(value)
  const timer = useRef<number>(undefined)
  useEffect(() => () => window.clearTimeout(timer.current), [])

  const search = (next: string, pause: number) => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => onChange(next.trim()), pause)
  }
  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type="search"
        autoComplete="off"
        maxLength={MAX_LENGTH}
        value={text}
        onChange={(event) => {
          setText(event.target.value)
          search(event.target.value, PAUSE)
        }}
        onKeyDown={(event) => {
          if (event.key !== 'Enter') return
          // Not the form around it.
          event.preventDefault()
          search(text, 0)
        }}
      />
    </div>
  )
}
