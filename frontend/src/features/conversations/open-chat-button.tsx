import type { ComponentProps, ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { useSession } from '@/features/identity/session'
import type { Role } from '@/features/identity/use-me'
import { messageOf } from '@/lib/api/errors'
import { conversationPath } from './paths'
import { useOpenConversation } from './queries'

type About = { complaintId: string } | { workOrderId: string } | 'general'

interface OpenChatButtonProps extends Pick<ComponentProps<typeof Button>, 'variant'> {
  area: Role
  about: About
  children: ReactNode
}

const requestFor = (about: About) => {
  if (about === 'general') return { scope: 'general' } as const
  return 'complaintId' in about
    ? ({ scope: 'complaint', complaint_id: about.complaintId } as const)
    : ({ scope: 'work_order', work_order_id: about.workOrderId } as const)
}

/** Nothing at all while nobody answers in the chat of this area. */
export function OpenChatButton({ area, about, children, ...button }: OpenChatButtonProps) {
  const { me } = useSession()
  const navigate = useNavigate()
  const open = useOpenConversation()
  if (!me.chat_areas.includes(area)) return null
  return (
    <Button
      type="button"
      disabled={open.isPending}
      onClick={() =>
        open.mutate(
          { ...requestFor(about), area },
          {
            onSuccess: ({ conversation_id }) =>
              void navigate(conversationPath(area, conversation_id)),
            onError: (error) => void toast.error(messageOf(error)),
          },
        )
      }
      {...button}
    >
      {open.isPending ? 'Opening…' : children}
    </Button>
  )
}
