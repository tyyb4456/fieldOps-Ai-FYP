import { AuthPage, SignInForm } from './auth-page'

export function SignInRoute() {
  return (
    <AuthPage>
      <SignInForm path="/sign-in" />
    </AuthPage>
  )
}
