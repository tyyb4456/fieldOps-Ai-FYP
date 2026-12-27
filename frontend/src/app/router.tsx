import { lazy } from 'react'
import { Navigate, Route, Routes } from 'react-router'
import { inOrder } from '@/features/identity/roles'
import { useSession } from '@/features/identity/session'
import { AcceptInvitationRoute } from '@/routes/auth/accept-invitation'
import { SignInRoute } from '@/routes/auth/sign-in'
import { NotFoundPage, NotFoundRoute } from '@/routes/not-found'
import { NotificationsRoute } from '@/routes/notifications'
import { ProfileRoute } from '@/routes/profile'
import { areaPath } from './areas'
import { RequireRole } from './require-role'
import { RequireSession } from './require-session'

// One file for each area, so nobody downloads the screens of another role.
const CustomerRoutes = lazy(() => import('@/routes/customer'))
const AdminRoutes = lazy(() => import('@/routes/admin'))
const TechnicianRoutes = lazy(() => import('@/routes/technician'))
// The same for every role, and only loaded by those who chat.
const ConversationRoutes = lazy(() => import('@/routes/conversations'))

export function AppRoutes() {
  return (
    <Routes>
      {/* Clerk's forms have their own steps below these paths. */}
      <Route path="/sign-in/*" element={<SignInRoute />} />
      <Route path="/accept-invitation/*" element={<AcceptInvitationRoute />} />
      <Route element={<RequireSession />}>
        <Route path="/" element={<OwnHome />} />
        <Route element={<RequireRole role="customer" />}>
          <Route path="/customer/notifications" element={<NotificationsRoute />} />
          <Route path="/customer/profile" element={<ProfileRoute />} />
          <Route
            path="/customer/conversations/*"
            element={<ConversationRoutes area="customer" />}
          />
          <Route path="/customer/*" element={<CustomerRoutes />} />
        </Route>
        <Route element={<RequireRole role="admin" />}>
          <Route path="/admin/notifications" element={<NotificationsRoute />} />
          <Route path="/admin/profile" element={<ProfileRoute />} />
          <Route path="/admin/conversations/*" element={<ConversationRoutes area="admin" />} />
          <Route path="/admin/*" element={<AdminRoutes />} />
        </Route>
        <Route element={<RequireRole role="technician" />}>
          <Route path="/technician/notifications" element={<NotificationsRoute />} />
          <Route
            path="/technician/conversations/*"
            element={<ConversationRoutes area="technician" />}
          />
          <Route path="/technician/*" element={<TechnicianRoutes />} />
        </Route>
        <Route path="*" element={<NotFoundRoute />} />
      </Route>
    </Routes>
  )
}

/** The area used last, or the first of the person's roles. */
function OwnHome() {
  const { me, lastArea } = useSession()
  const area = lastArea && me.roles.includes(lastArea) ? lastArea : inOrder(me.roles)[0]
  return area ? <Navigate to={areaPath(area)} replace /> : <NotFoundPage />
}
