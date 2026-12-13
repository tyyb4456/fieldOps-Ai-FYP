import { Link } from 'react-router'
import { Notice } from '@/components/layout/notice'
import { Page } from '@/components/layout/page'
import { Button } from '@/components/ui/button'

const TEXT = 'The address may be wrong, or the page was moved.'

const HomeLink = () => (
  <Button asChild>
    <Link to="/">Go to your home</Link>
  </Button>
)

/** Inside an area, with its navigation. */
export function NotFoundPage() {
  return (
    <Page title="Page not found">
      <p className="mb-4 text-muted-foreground">{TEXT}</p>
      <HomeLink />
    </Page>
  )
}

export function NotFoundRoute() {
  return (
    <Notice title="Page not found">
      <p>{TEXT}</p>
      <HomeLink />
    </Notice>
  )
}
