import { createContext, useContext, useSyncExternalStore } from 'react'
import type { Chats } from './chats'

export const ChatsContext = createContext<Chats | null>(null)

export function useChats(): Chats {
  const chats = useContext(ChatsContext)
  if (!chats) throw new Error('useChats needs a signed-in person')
  return chats
}

export function useChatState(id: string) {
  const chats = useChats()
  return useSyncExternalStore(chats.subscribe, () => chats.state(id))
}
