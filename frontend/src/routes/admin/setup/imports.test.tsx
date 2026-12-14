import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import type { Import, ImportRow } from '@/features/admin/setup/import-queries'
import { importJob, importRow, openSetup, setupStatus, someSetup } from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { dialog, isClosed, press, send } from '@/test/dialog'
import { answerGet, answerPost, page, refusal, server, url } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. */
let job: Import
let rows: ImportRow[]
let rowRequests: Request[]

beforeEach(() => {
  someSetup()
  job = importJob()
  rows = [importRow()]
  answerGet('/admin/imports', () => page([job]))
  answerGet('/admin/imports/:id', () => Response.json(job))
  rowRequests = answerGet('/admin/imports/:id/rows', () => page(rows))
})

const FILE = new File(['code,name\nHVAC,Cooling\n'], 'my skills.csv', { type: 'text/csv' })
const choose = (file = FILE) => userEvent.upload(screen.getByLabelText('Your CSV file'), file)

/** Answers the upload, and keeps the keys. */
function answerUpload(...answers: (() => Response)[]) {
  const keys: (string | null)[] = []
  server.use(
    http.post(url('/admin/imports'), ({ request }) => {
      keys.push(request.headers.get('Idempotency-Key'))
      return (answers[keys.length - 1] ?? answers.at(-1)!)()
    }),
  )
  return keys
}
const uploaded = () => HttpResponse.json({ import_id: job.id }, { status: 201 })

describe('uploading a file', () => {
  it('opens the page of the import', async () => {
    const keys = answerUpload(uploaded)
    openSetup('/import')
    await heading('Import')
    await choose()
    await press('Upload and check')

    await heading('Import: Skills')
    expect(keys).toHaveLength(1)
    expect(keys[0]).toBeTruthy()
  })

  it('asks for a file first', async () => {
    const keys = answerUpload(uploaded)
    openSetup('/import')
    await heading('Import')
    await press('Upload and check')

    expect(screen.getByText('Choose a file first.')).toBeVisible()
    expect(screen.getByLabelText('Your CSV file')).toHaveFocus()
    expect(keys).toHaveLength(0)
  })

  it('says what is wrong with the file, until another one is chosen', async () => {
    const message = 'These columns are missing: name.'
    const keys = answerUpload(() => refusal(422, 'IMPORT_FILE_INVALID', {}, message), uploaded)
    openSetup('/import')
    await heading('Import')
    await choose()
    await press('Upload and check')
    expect(await screen.findByRole('alert')).toHaveTextContent(message)

    await choose(new File(['code,name\nA,B\n'], 'better.csv', { type: 'text/csv' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await press('Upload and check')
    await heading('Import: Skills')
    expect(new Set(keys).size).toBe(2)
  })

  it('explains a file that was changed after it was chosen', async () => {
    answerUpload(uploaded)
    openSetup('/import')
    await heading('Import')
    const gone = new File(['x'], 'gone.csv', { type: 'text/csv' })
    gone.arrayBuffer = () => Promise.reject(new DOMException('gone', 'NotReadableError'))
    await choose(gone)
    await press('Upload and check')

    expect(await screen.findByRole('alert')).toHaveTextContent(/Choose it again/)
  })

  it('warns when earlier data is missing, and keeps the choice in the address', async () => {
    answerGet('/admin/setup/status', () =>
      setupStatus({
        counts: {
          skills: 1,
          regions: 0,
          asset_types: 0,
          technicians: 0,
          customers: 0,
          contacts: 0,
          assets: 0,
        },
      }),
    )
    openSetup('/import?type=assets')
    expect(
      await screen.findByText(/There are no equipment types and no customers yet/),
    ).toBeVisible()

    await userEvent.selectOptions(screen.getByLabelText('What do you want to import?'), '1. Skills')
    expect(screen.queryByText(/There are no/)).not.toBeInTheDocument()
    expect(window.location.search).toBe('?type=skills')
  })

  it('downloads the template with the sign-in', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:template')
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const requests = answerGet(
      '/admin/imports/templates/:type',
      () => new Response('code,name\n', { headers: { 'Content-Type': 'text/csv' } }),
    )
    openSetup('/import?type=regions')
    await heading('Import')
    await press('Download template')

    await waitFor(() => expect(click).toHaveBeenCalledOnce())
    expect((click.mock.instances[0] as unknown as HTMLAnchorElement).download).toBe('regions.csv')
    expect(requests[0]!.url).toContain('/templates/regions')
    expect(requests[0]!.headers.get('Authorization')).toMatch(/^Bearer /)
  })

  it('shows only the list to somebody who may not change anything', async () => {
    openSetup('/import', ['setup:read'])

    expect(await screen.findByRole('link', { name: 'skills.csv' })).toHaveAttribute(
      'href',
      '/admin/setup/import/i1',
    )
    expect(screen.queryByRole('button', { name: 'Upload and check' })).not.toBeInTheDocument()
  })

  it('says when nothing was imported yet', async () => {
    answerGet('/admin/imports', () => page([]))
    openSetup('/import')
    expect(await screen.findByText('Nothing was imported yet')).toBeVisible()
  })
})

const open = async () => {
  const shown = openSetup('/import/i1')
  await heading('Import: Skills')
  return shown
}

describe('one import', () => {
  it('shows how far the check is, and finds out by itself when it is done', async () => {
    job = importJob({
      status: 'validating',
      counts: { ...job.counts, total: 5000, create: 1200, update: 0, unchanged: 0, error: 0 },
      allowed_actions: ['cancel'],
    })
    await open()
    expect(screen.getByText('1,200 of 5,000 rows')).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Apply/ })).not.toBeInTheDocument()
    expect(rowRequests).toHaveLength(0)

    job = importJob()
    expect(
      await screen.findByRole('button', { name: 'Apply 3 rows' }, { timeout: 5000 }),
    ).toBeVisible()
  })

  it('shows the rows with errors first, and applies the others', async () => {
    const posted = answerPost('/admin/imports/i1/commit', () => {
      job = importJob({ status: 'committing', allowed_actions: [], version: 5 })
      return Response.json({ import_id: 'i1' }, { status: 202 })
    })
    await open()
    expect(screen.getByText(/1 row with errors will be left out/)).toBeVisible()
    const list = within(await screen.findByRole('list', { name: 'Rows of the file' }))
    expect(list.getByText('Row 4')).toBeVisible()
    expect(list.getByText('Write yes or no.')).toBeVisible()
    expect(new URL(rowRequests[0]!.url).searchParams.get('action')).toBe('error')

    await press('Apply 3 rows')
    expect(dialog().getByText(/No invitations are sent/)).toBeVisible()
    await send('Apply')
    await isClosed()

    expect(posted[0]!.body).toEqual({ expected_version: 4 })
    expect(posted[0]!.key).toBeTruthy()
    expect(await screen.findByText('The changes are being applied')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Cancel import' })).not.toBeInTheDocument()
  })

  it('stays open after a conflict, and shows the new state', async () => {
    answerPost('/admin/imports/i1/commit', () => {
      job = importJob({ status: 'cancelled', allowed_actions: [] })
      return refusal(409, 'IMPORT_NOT_VALIDATED', {}, 'This import cannot be applied now.')
    })
    await open()
    await press('Apply 3 rows')
    await send('Apply')

    expect(await dialog().findByText('This import cannot be applied now.')).toBeVisible()
    expect(await dialog().findByText(/This is not possible any more/)).toBeVisible()
    expect(dialog().getByRole('button', { name: 'Apply' })).toBeDisabled()
  })

  it('cancels an import', async () => {
    const posted = answerPost('/admin/imports/i1/cancel', () => {
      job = importJob({ status: 'cancelled', allowed_actions: [] })
      return Response.json({ import_id: 'i1' })
    })
    await open()
    await press('Cancel import')
    await send('Cancel import')
    await isClosed()

    expect(posted).toHaveLength(1)
    expect(screen.getByRole('heading', { name: 'It was cancelled' })).toBeVisible()
    expect(screen.getByText('Nothing was saved.')).toBeVisible()
  })

  it('leads on after the result', async () => {
    job = importJob({
      type: 'technicians',
      status: 'completed',
      counts: { ...job.counts, error: 0, applied: 3 },
      allowed_actions: [],
    })
    openSetup('/import/i1')

    expect(await screen.findByRole('heading', { name: '3 rows applied' })).toBeVisible()
    expect(screen.getByRole('link', { name: 'Invitations' })).toHaveAttribute(
      'href',
      '/admin/setup/invitations',
    )
    expect(screen.getByRole('link', { name: 'Next: customers' })).toHaveAttribute(
      'href',
      '/admin/setup/import?type=customers',
    )
  })

  it('says when there is nothing to apply', async () => {
    job = importJob({
      counts: { ...job.counts, create: 0, update: 0, unchanged: 4, error: 0 },
      allowed_actions: ['cancel'],
    })
    await open()

    expect(screen.getByText(/saved like this already/)).toBeVisible()
    expect(screen.queryByRole('button', { name: /^Apply/ })).not.toBeInTheDocument()
  })

  it('explains a failed import, and rows that were deleted', async () => {
    job = importJob({
      status: 'failed',
      problem: 'not_an_admin',
      counts: { ...job.counts, applied: 1 },
      has_rows: false,
      allowed_actions: [],
    })
    await open()

    expect(screen.getByText(/no longer an admin/)).toBeVisible()
    expect(screen.getByText(/1 row was applied before/)).toBeVisible()
    expect(screen.getByText(/were deleted after some time/)).toBeVisible()
    expect(rowRequests).toHaveLength(0)
  })

  it('says when there is no such import', async () => {
    answerGet('/admin/imports/:id', () => refusal(404, 'NOT_FOUND'))
    openSetup('/import/i9')

    expect(await screen.findByText('This was not found')).toBeVisible()
  })
})
