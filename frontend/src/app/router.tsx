import { Navigate, Route, Routes } from 'react-router'
import { AcceptInvitationRoute } from '@/routes/auth/accept-invitation'
import { SignInRoute } from '@/routes/auth/sign-in'
import { HomeRoute } from '@/routes/home'
import { RequireSession } from './require-session'

export function AppRoutes() {
  return (
    <Routes>
      {/* Clerk's forms have their own steps below these paths. */}
      <Route path="/sign-in/*" element={<SignInRoute />} />
      <Route path="/accept-invitation/*" element={<AcceptInvitationRoute />} />
      <Route element={<RequireSession />}>
        <Route path="/" element={<HomeRoute />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
