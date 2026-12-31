import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { kindOf, type Kind } from './kind'

const LINE = 'fill-none stroke-drawing-line'

const DRAWINGS: Record<Kind, ReactNode> = {
  cooling: (
    <>
      <rect x="8" y="14" width="104" height="40" rx="11" className="fill-drawing" />
      <path d="M8 40h104v3a11 11 0 0 1-11 11H19A11 11 0 0 1 8 43z" className="fill-drawing-shade" />
      <rect x="20" y="42" width="80" height="6" rx="3" className="fill-drawing-line" />
      <circle cx="99" cy="26" r="4" className="fill-drawing-detail" />
      <path d="M34 64q-5 8 0 16M60 64q-5 8 0 16M86 64q-5 8 0 16" className={LINE} strokeWidth="5" />
    </>
  ),
  cold: (
    <>
      <rect x="32" y="4" width="56" height="80" rx="9" className="fill-drawing" />
      <path d="M76 4h3a9 9 0 0 1 9 9v62a9 9 0 0 1-9 9h-3z" className="fill-drawing-shade" />
      <path d="M32 32h56" className={LINE} strokeWidth="4" strokeLinecap="butt" />
      <path d="M42 14v10M42 42v18" className={LINE} strokeWidth="5" />
      <path
        d="M61 46v22M51.5 51.5l19 11M70.5 51.5l-19 11"
        className="fill-none stroke-drawing-detail"
        strokeWidth="4"
      />
    </>
  ),
  pump: (
    <>
      <rect x="14" y="72" width="92" height="9" rx="4" className="fill-drawing-line" />
      <path d="M62 64h10v10H62zM92 64h10v10H92z" className="fill-drawing-line" />
      <rect x="54" y="32" width="52" height="34" rx="9" className="fill-drawing" />
      <path d="M70 34v30M82 34v30M94 34v30" className="stroke-drawing-shade" strokeWidth="5" />
      <path d="M30 8h18v24H30z" className="fill-drawing-line" />
      <rect x="25" y="5" width="28" height="9" rx="3" className="fill-drawing-line" />
      <circle cx="39" cy="49" r="25" className="fill-drawing-detail" />
      <circle cx="39" cy="49" r="11" className="fill-drawing" />
      <path d="M39 49l5-5" className={LINE} strokeWidth="4" />
    </>
  ),
  generator: (
    <>
      <path d="M28 20V8h12" className={LINE} strokeWidth="6" />
      <path d="M20 70h16v11H20zM84 70h16v11H84z" className="fill-drawing-line" />
      <rect x="10" y="20" width="100" height="52" rx="9" className="fill-drawing" />
      <path d="M10 56h100v7a9 9 0 0 1-9 9H19a9 9 0 0 1-9-9z" className="fill-drawing-shade" />
      <path d="M22 32h34M22 41h34M22 50h34" className={LINE} strokeWidth="5" />
      <path d="M88 26L74 46h11l-5 17 16-22H85z" className="fill-drawing-detail" />
    </>
  ),
  other: (
    <>
      <path d="M26 70h14v11H26zM80 70h14v11H80z" className="fill-drawing-line" />
      <rect x="16" y="14" width="88" height="58" rx="10" className="fill-drawing" />
      <path
        d="M16 56h88v6a10 10 0 0 1-10 10H26a10 10 0 0 1-10-10z"
        className="fill-drawing-shade"
      />
      <circle cx="42" cy="36" r="13" className="fill-drawing-detail" />
      <path d="M42 36l5-6" className={LINE} strokeWidth="4" />
      <path d="M68 30h24M68 42h16" className={LINE} strokeWidth="5" />
    </>
  ),
}

interface EquipmentPictureProps {
  /** The name of the type, as the organization wrote it. */
  type: string | null | undefined
  className?: string
}

/** Only a decoration: the name of the equipment always stands beside it in words. */
export function EquipmentPicture({ type, className }: EquipmentPictureProps) {
  const kind = kindOf(type)
  return (
    <svg
      aria-hidden
      data-kind={kind}
      // With room around the drawing. A padding in percent would depend on what is around it.
      viewBox="-16 -12 152 114"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={cn('block h-auto w-full rounded-lg bg-area', className)}
    >
      {DRAWINGS[kind]}
    </svg>
  )
}
