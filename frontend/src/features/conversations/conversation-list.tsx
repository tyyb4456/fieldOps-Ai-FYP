import { SearchX, MessagesSquare } from 'lucide-react'
import { Link, useLocation } from 'react-router'
import { DateTime } from '@/components/date-time'
import { LoadMore } from '@/components/load-more'
import { SearchField } from '@/components/search-field'
import { EmptyState, QueryState } from '@/components/states'
import { Button } from '@/components/ui/button'
import type { Role } from '@/features/identity/use-me'
import { useFilters } from '@/lib/use-filters'
import { conversationPath } from './paths'
import { useConversations, type ListedConversation } from './queries'

interface ConversationListProps {
  area: Role
  /** The one beside the list. */
  openId?: string
}

export function ConversationList({ area, openId }: ConversationListProps) {
  const [parameters, filter] = useFilters()
  const text = parameters.get('q') ?? ''
  const query = useConversations(area, text)
  return (
    <>
      <div className="mb-4">
        <SearchField
          label="Search by name or number"
          value={text}
          onChange={(next) => filter({ q: next })}
        />
      </div>
      <QueryState
        query={query}
        isEmpty={(items) => items.length === 0}
        empty={text ? <NothingFound text={text} /> : <NoneYet area={area} />}
      >
        {(items) => (
          <>
            <ul aria-label="Your chats" className="flex flex-col gap-2">
              {items.map((item) => (
                <Item
                  key={item.conversation_id}
                  item={item}
                  isOpen={item.conversation_id === openId}
                />
              ))}
            </ul>
            <LoadMore query={query} />
          </>
        )}
      </QueryState>
    </>
  )
}

function Item({ item, isOpen }: { item: ListedConversation; isOpen: boolean }) {
  // The search stays when another chat is opened beside the list.
  const { search } = useLocation()
  const { area, conversation_id, title, last_message_preview, last_activity_at } = item
  const about = item.linked_work_order_reference ?? item.linked_complaint_reference
  return (
    <li className="relative rounded-2xl border bg-card p-3 hover:border-primary/50 has-focus-visible:ring-3 has-focus-visible:ring-ring/50 has-aria-[current=page]:border-primary has-aria-[current=page]:bg-accent">
      <Link
        to={{ pathname: conversationPath(area, conversation_id), search }}
        aria-current={isOpen ? 'page' : undefined}
        className="line-clamp-2 font-medium wrap-anywhere outline-none after:absolute after:inset-0"
      >
        {title}
      </Link>
      <p className="line-clamp-2 text-sm wrap-anywhere text-muted-foreground">
        {last_message_preview || 'No messages yet'}
      </p>
      <p className="mt-1 text-xs text-muted-foreground">
        {/* The automatic name has it already. */}
        {about && !title.includes(about) && `${about} · `}
        <DateTime at={last_activity_at} />
      </p>
    </li>
  )
}

const NothingFound = ({ text }: { text: string }) => (
  <EmptyState title="Nothing was found" icon={SearchX}>
    No chat fits “{text}”. Try another name, or the number of the complaint or job.
  </EmptyState>
)

function NoneYet({ area }: { area: Role }) {
  if (area === 'customer') {
    return (
      <EmptyState
        title="No conversations yet"
        icon={MessagesSquare}
        action={
          <Button asChild variant="outline">
            <Link to="/customer/complaints">Go to my complaints</Link>
          </Button>
        }
      >
        Report a problem in the chat, or open one of your complaints to chat about it.
      </EmptyState>
    )
  }
  return (
    <EmptyState title="No chats yet" icon={MessagesSquare}>
      Start a new chat, or open a {area === 'admin' ? 'complaint' : 'job'} to chat about it.
    </EmptyState>
  )
}
