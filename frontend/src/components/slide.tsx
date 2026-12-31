import { useEffect, useRef, useState, type PointerEvent, type MouseEvent } from 'react'
import { ArrowRight, LoaderCircle } from 'lucide-react'
import { cn } from '@/lib/utils'

/** How far the thumb has to go. */
const ENOUGH = 0.85
/** A finger is never quite still. */
const TREMBLE = 6
/** How long the question after a tap stays. */
const ASKS_FOR = 5000

interface SlideProps {
  /** What it does, for example "Start the work". */
  children: string
  pendingLabel: string
  isPending: boolean
  onConfirm: () => void
}

/**
 * For an action that must not happen by a touch in a pocket. A finger slides it to the end, or taps
 * twice when sliding is too hard (WCAG 2.5.7). The keyboard, a screen reader and a mouse press it
 * like any button.
 */
export function Slide({ children, pendingLabel, isPending, onConfirm }: SlideProps) {
  const button = useRef<HTMLButtonElement>(null)
  const thumb = useRef<HTMLSpanElement>(null)
  const drag = useRef<{ from: number; way: number; moved: number } | null>(null)
  const pointer = useRef('')
  // The browser also sends a click after a slide.
  const wasSlid = useRef(false)
  const [asksAgain, setAsksAgain] = useState(false)

  useEffect(() => {
    if (!asksAgain) return
    const timer = setTimeout(() => setAsksAgain(false), ASKS_FOR)
    return () => clearTimeout(timer)
  }, [asksAgain])

  /** Without React, so that it stays under the finger also on a slow phone. */
  const move = (pixels: number, isHeld: boolean) => {
    if (!thumb.current) return
    thumb.current.style.transitionDuration = isHeld ? '0ms' : ''
    thumb.current.style.transform = pixels ? `translateX(${pixels}px)` : ''
  }
  const confirm = () => {
    setAsksAgain(false)
    if (!isPending) onConfirm()
  }

  const onPointerDown = (event: PointerEvent) => {
    pointer.current = event.pointerType
    wasSlid.current = false
    if (isPending || !event.isPrimary || !button.current || !thumb.current) return
    const way =
      button.current.clientWidth - thumb.current.offsetWidth - 2 * thumb.current.offsetLeft
    drag.current = { from: event.clientX, way, moved: 0 }
    button.current.setPointerCapture?.(event.pointerId)
  }
  const onPointerMove = (event: PointerEvent) => {
    const now = drag.current
    if (!now) return
    now.moved = Math.min(Math.max(event.clientX - now.from, 0), now.way)
    if (now.moved > TREMBLE) wasSlid.current = true
    move(now.moved, true)
  }
  const onPointerUp = () => {
    const now = drag.current
    drag.current = null
    move(0, false)
    if (now && now.way > 0 && now.moved >= now.way * ENOUGH) confirm()
  }
  const onPointerCancel = () => {
    drag.current = null
    move(0, false)
  }
  const onClick = (event: MouseEvent) => {
    if (wasSlid.current) {
      wasSlid.current = false
      return
    }
    // `detail` is 0 when no pointer has pressed it.
    if (event.detail > 0 && pointer.current === 'touch' && !asksAgain) setAsksAgain(true)
    else confirm()
  }

  return (
    <button
      ref={button}
      type="button"
      // Not `disabled`: the focus would be lost.
      aria-disabled={isPending}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onClick={onClick}
      className="relative flex h-14 w-full max-w-sm touch-pan-y items-center justify-center rounded-full bg-card pr-4 pl-20 font-semibold text-card-foreground inset-ring-2 inset-ring-foreground/15 outline-none select-none focus-visible:ring-3 focus-visible:ring-ring"
    >
      <span
        ref={thumb}
        aria-hidden
        className={cn(
          'absolute top-1 left-1 flex h-12 w-16 items-center justify-center rounded-full bg-area text-area-foreground shadow-md transition-transform duration-300 ease-out motion-reduce:transition-none',
          isPending && 'opacity-60',
        )}
      >
        {isPending ? (
          <LoaderCircle className="size-5 animate-spin motion-reduce:animate-none" />
        ) : (
          <ArrowRight className="size-6" />
        )}
      </span>
      <span aria-live="polite">
        {isPending ? pendingLabel : asksAgain ? 'Tap again to do it' : children}
      </span>
    </button>
  )
}
