import { useSession } from '@/features/identity/session'
import { TimeOff } from '@/features/time-off/time-off'
import { ProfileRoute } from '@/routes/profile'

export function TechnicianProfile() {
  const mayChange = useSession().me.permissions.includes('availability:update_own')
  return (
    <ProfileRoute>
      <TimeOff title="My time off" whose={null} mayChange={mayChange} />
    </ProfileRoute>
  )
}
