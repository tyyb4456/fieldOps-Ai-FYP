import { useEffect, useLayoutEffect, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { Chats } from './chats'
import { ChatsContext } from './chats-context'

/** For one person in one organization. Nobody else gets their drafts. */
export function ChatsProvider({ children }: { children: ReactNode }) {
  const api = useApi()
  const queries = useQueryClient()
  const [chats] = useState(() => new Chats(queries))
  useLayoutEffect(() => {
    chats.connectTo(api)
  }, [chats, api])
  useEffect(() => () => chats.stop(), [chats])
  return <ChatsContext value={chats}>{children}</ChatsContext>
}
