import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http } from 'msw'
import { heading } from '@/test/customer'
import { found, part, pdfFile, showsPdfs } from '@/test/knowledge'
import { answerGet, refusal, server, url } from '@/test/server'
import { emptyTechnician, openAsTechnician } from '@/test/technician'
import type { Found } from '@/features/knowledge/queries'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let answer: Found
let asked: unknown[]

beforeEach(() => {
  emptyTechnician()
  answer = found()
  asked = []
  server.use(
    http.post(url('/knowledge/search'), async ({ request }) => {
      asked.push(await request.json())
      return Response.json(answer)
    }),
  )
})
afterEach(() => vi.restoreAllMocks())

async function search(text = ' E4 ') {
  openAsTechnician('/technician/knowledge')
  await heading('Knowledge')
  await userEvent.type(screen.getByRole('searchbox'), text)
  await userEvent.click(screen.getByRole('button', { name: 'Search' }))
}

const openFirst = async () =>
  userEvent.click(await screen.findByRole('link', { name: /^Open the document Pump P-1/ }))

it('finds a part of a manual, and opens the manual at its page', async () => {
  const made = showsPdfs()
  const files = answerGet('/knowledge/documents/d1/versions/v1/file', pdfFile)
  await search()
  const results = await screen.findByRole('list', { name: 'Results' })
  expect(results).toHaveTextContent('Rev. B · Pages 12 to 13 · Error codes')
  expect(results).toHaveTextContent('For Acme P-1')
  expect(asked).toEqual([{ query: 'E4', limit: 5 }])
  // What somebody asks is in no address.
  expect(window.location.href).not.toContain('E4')

  await openFirst()
  await heading('Pump P-1, service manual')
  expect(await screen.findByTitle('The document')).toHaveAttribute('src', 'blob:pdf#page=12')
  expect(made[0]!.type).toBe('application/pdf')
  expect(files).toHaveLength(1)

  // Back, the question and its results are still there.
  await userEvent.click(screen.getByRole('button', { name: 'Go back' }))
  await heading('Knowledge')
  expect(screen.getByRole('searchbox')).toHaveValue('E4')
  expect(await screen.findByRole('list', { name: 'Results' })).toBeInTheDocument()
})

it('opens the manual in a tab where the browser has no viewer', async () => {
  showsPdfs(false)
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  answerGet('/knowledge/documents/d1/versions/v1/file', pdfFile)
  await search()
  await openFirst()
  await userEvent.click(await screen.findByRole('button', { name: 'Open in a new tab' }))
  expect(open).toHaveBeenCalledWith('blob:pdf#page=12', '_blank')
  expect(screen.queryByTitle('The document')).not.toBeInTheDocument()
  expect(screen.getByText('Go to page 12 in the document.')).toBeInTheDocument()
})

it('shows the text of a document as text', async () => {
  answer = found({ items: [part({ excerpt: '<img src=x onerror=alert(1)>', is_cut: true })] })
  await search()
  const results = await screen.findByRole('list', { name: 'Results' })
  expect(results).toHaveTextContent('<img src=x onerror=alert(1)> …')
  expect(within(results).queryByRole('img')).not.toBeInTheDocument()
})

it('says that nothing was found, and which code is unknown', async () => {
  answer = found({ items: [], identifiers_not_found: ['E99'] })
  await search('E99')
  expect(await screen.findByText('Nothing was found')).toBeInTheDocument()
  expect(screen.getByText('No document has the code E99.')).toBeInTheDocument()
})

it('does not say that nothing was found when it could not search everything', async () => {
  answer = found({ items: [], complete: false })
  await search('noise')
  expect(await screen.findByText(/search is not fully available/)).toBeInTheDocument()
  expect(screen.queryByText('Nothing was found')).not.toBeInTheDocument()
})

it('explains a document that cannot be shown', async () => {
  answerGet('/knowledge/documents/d1/versions/v1/file', () => refusal(404, 'NOT_FOUND'))
  openAsTechnician('/technician/knowledge/d1/versions/v1/original')
  expect(await screen.findByText(/cannot be shown in the app/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Go back' }))
  await waitFor(() => expect(window.location.pathname).toBe('/technician/knowledge'))
})
