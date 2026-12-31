import { MessagesSquare } from 'lucide-react'
import { Route, Routes, useParams } from 'react-router'
import { IconSpot } from '@/components/icon-spot'
import { Page } from '@/components/layout/page'
import { Chat } from '@/features/conversations/chat'
import { ConversationList } from '@/features/conversations/conversation-list'
import { OpenChatButton } from '@/features/conversations/open-chat-button'
import { PAGE_NAMES } from '@/features/conversations/words'
import { useSession } from '@/features/identity/session'
import type { Role } from '@/features/identity/use-me'
import { useIsWide } from '@/lib/use-is-wide'
import { NotFoundPage } from '@/routes/not-found'

interface AreaProps {
  area: Role
}

export default function ConversationRoutes({ area }: AreaProps) {
  const { me } = useSession()
  // Nobody answers in this area, so there is no chat.
  if (!me.chat_areas.includes(area)) return <NotFoundPage />
  return (
    <Routes>
      {/* One route for both, so the list beside the chat stays as it is. */}
      <Route path=":conversationId?" element={<Conversations area={area} />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}

/**
 * One of the two on a phone and a tablet, and both beside each other where there is room. The
 * chat keeps its place, so turning a tablet does not close an open form in it.
 */
function Conversations({ area }: AreaProps) {
  const { conversationId: id } = useParams()
  const isWide = useIsWide()
  // Nothing of another chat stays open.
  const chat = id && <Chat key={id} id={id} area={area} isBeside={isWide} />
  return (
    <div
      className={
        isWide
          ? 'grid min-h-0 flex-1 grid-cols-[20rem_minmax(0,1fr)] grid-rows-[minmax(0,1fr)]'
          : 'contents'
      }
    >
      {(isWide || !chat) && (
        <div className={isWide ? 'overflow-y-auto border-r p-4' : 'contents'}>
          <List area={area} openId={id} />
        </div>
      )}
      {(isWide || chat) && (
        <div className={isWide ? 'flex min-h-0 min-w-0 flex-col' : 'contents'}>
          {chat || (
            <div className="m-auto flex flex-col items-center gap-3 p-8 text-center text-muted-foreground">
              <IconSpot icon={MessagesSquare} className="size-16" />
              <p>Choose a chat from the list.</p>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function List({ area, openId }: AreaProps & { openId?: string }) {
  return (
    <Page
      title={PAGE_NAMES[area]}
      hasOwnTitle={openId === undefined}
      action={
        area === 'customer' ? (
          // The form stays the main way (ADR 0010, decision 9).
          <OpenChatButton area={area} about={{ newProblem: true }} variant="outline">
            Report a problem in the chat
          </OpenChatButton>
        ) : (
          <OpenChatButton area={area} about="general">
            New chat
          </OpenChatButton>
        )
      }
    >
      <ConversationList area={area} openId={openId} />
    </Page>
  )
}
