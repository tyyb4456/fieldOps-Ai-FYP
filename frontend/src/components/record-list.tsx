import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { useIsWide } from '@/lib/use-is-wide'
import { cn } from '@/lib/utils'

export interface Column<Item> {
  title: string
  cell: (item: Item) => ReactNode
  className?: string
}

interface RecordListProps<Item> {
  /** What the table shows, for screen readers. */
  label: string
  items: Item[]
  keyOf: (item: Item) => string
  /** The whole row or card opens this. */
  link: (item: Item) => { to: string; text: string }
  linkTitle: string
  columns: Column<Item>[]
  /** Below the link, on a phone. */
  card: (item: Item) => ReactNode
}

const FOCUS = 'has-focus-visible:ring-3 has-focus-visible:ring-ring/50'
const COVER = 'font-medium outline-none after:absolute after:inset-0'

/** A table where there is room, and cards on a phone (Doc 10 §6.2). */
export function RecordList<Item>(props: RecordListProps<Item>) {
  const { label, items, keyOf, link, linkTitle, columns, card } = props
  if (!useIsWide()) {
    return (
      <ul aria-label={label} className="flex flex-col gap-3">
        {items.map((item) => (
          <li
            key={keyOf(item)}
            className={cn('relative rounded-lg border bg-card p-4 hover:border-primary/50', FOCUS)}
          >
            <Link to={link(item).to} className={COVER}>
              {link(item).text}
            </Link>
            {card(item)}
          </li>
        ))}
      </ul>
    )
  }
  return (
    <div className="rounded-lg border bg-card">
      <table className="w-full text-left text-sm">
        <caption className="sr-only">{label}</caption>
        <thead className="border-b text-muted-foreground">
          <tr>
            {[linkTitle, ...columns.map(({ title }) => title)].map((title) => (
              <th key={title} scope="col" className="px-4 py-3 font-medium">
                {title}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y">
          {items.map((item) => (
            <tr
              key={keyOf(item)}
              className={cn('relative hover:bg-muted/50 has-focus-visible:ring-inset', FOCUS)}
            >
              <th scope="row" className="min-w-24 px-4 py-3 align-top font-medium">
                <Link to={link(item).to} className={COVER}>
                  {link(item).text}
                </Link>
              </th>
              {columns.map(({ title, cell, className }) => (
                <td key={title} className={cn('px-4 py-3 align-top wrap-anywhere', className)}>
                  {cell(item)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
