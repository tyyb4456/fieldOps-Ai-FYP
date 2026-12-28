import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { asset, complaint, emptyLists, heading, ID, openAs, savedFile } from '@/test/customer'
import { dialog, press, send } from '@/test/dialog'
import { nextLook } from '@/features/files/queries'
import { answerGet, answerPost, answerUpload, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const NEW = '/customer/complaints/new'
const PAGE = `/customer/complaints/${ID}`

let current = complaint()

beforeEach(() => {
  emptyLists()
  current = complaint({ allowed_actions: ['add_note', 'add_files', 'cancel'] })
  answerGet('/me/assets', () => Response.json({ items: [asset()], next_cursor: null }))
  answerGet('/complaints/:id', () => Response.json(current))
  // After the one above, which would take this path too.
  answerGet('/complaints/similar', () => Response.json({ items: [] }))
})

const photo = (name = 'leak.jpg', type = 'image/jpeg', bytes = 2000) =>
  new File([new Uint8Array(bytes)], name, { type })

/** Without the browser's own check of the type, as when a file is dropped. */
const user = () => userEvent.setup({ applyAccept: false })
const chooseFiles = async (...files: File[]) =>
  user().upload(await screen.findByTestId('choose-files'), files)

const saved = (change: Partial<ReturnType<typeof savedFile>> = {}) =>
  Response.json(savedFile(change), { status: 201 })

async function fillReport() {
  openAs(NEW)
  await userEvent.click(await screen.findByRole('radio', { name: /^Water pump/ }))
  await userEvent.type(screen.getByRole('textbox', { name: 'What is wrong?' }), 'It drips.')
}

const created = () =>
  Response.json(
    { complaint_id: ID, display_reference: 'FO-7', status: 'pending_admin_review' },
    { status: 201 },
  )

describe('a new complaint with photos', () => {
  it('saves the complaint first, then each photo, and opens the complaint', async () => {
    const reports = answerPost('/complaints', created)
    const uploads = answerUpload('/complaints/:id/files', ({ name }) => saved({ file_name: name }))
    await fillReport()
    await chooseFiles(photo('leak.jpg'), photo('plan.pdf', 'application/pdf'))

    expect(screen.getAllByText(/^Waits to be sent/)).toHaveLength(2)
    expect(screen.getByRole('img', { name: 'Chosen photo leak.jpg' })).toBeInTheDocument()
    expect(uploads).toHaveLength(0)

    await press('Send report')

    await heading('FO-7')
    expect(reports).toHaveLength(1)
    expect(uploads.map(({ path, name, draft }) => [path, name, draft])).toEqual([
      [`/api/v1/complaints/${ID}/files`, 'leak.jpg', 'false'],
      [`/api/v1/complaints/${ID}/files`, 'plan.pdf', 'false'],
    ])
    expect(new Set(uploads.map(({ key }) => key)).size).toBe(2)
  })

  it('sends a failed photo again with its own key, and never the complaint', async () => {
    const reports = answerPost('/complaints', created)
    let calls = 0
    const uploads = answerUpload('/complaints/:id/files', ({ name }) =>
      name === 'leak.jpg' && calls++ < 4 ? Response.error() : saved({ file_name: name }),
    )
    await fillReport()
    await chooseFiles(photo('leak.jpg'), photo('valve.png', 'image/png'))
    await press('Send report')

    expect(
      await screen.findByText(/Some photos or files were not sent/, {}, { timeout: 10_000 }),
    ).toBeInTheDocument()
    expect(screen.getByText(/The server could not be reached/)).toBeInTheDocument()
    // The second photo may still be on its way.
    expect(await screen.findByText('1 of 2 sent.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Try again to send leak.jpg' }))

    await heading('FO-7')
    expect(reports).toHaveLength(1)
    const leak = uploads.filter(({ name }) => name === 'leak.jpg')
    expect(leak.length).toBeGreaterThan(1)
    expect(new Set(leak.map(({ key }) => key)).size).toBe(1)
  }, 20_000)

  it('can go on without a photo that failed', async () => {
    answerPost('/complaints', created)
    answerUpload('/complaints/:id/files', () =>
      refusal(429, 'RATE_LIMITED', { remaining: 0 }, 'You have sent many files. Wait a while.'),
    )
    await fillReport()
    await chooseFiles(photo())
    await press('Send report')

    expect(await screen.findByText(/You have sent many files/)).toBeInTheDocument()
    await press('Go to the complaint')
    await heading('FO-7')
  })

  it('refuses what cannot be sent before anything goes, and can remove it', async () => {
    const reports = answerPost('/complaints', created)
    const uploads = answerUpload('/complaints/:id/files', () => saved())
    await fillReport()
    await chooseFiles(
      photo('clip.mp4', 'video/mp4'),
      photo('huge.jpg', 'image/jpeg', 10 * 1024 * 1024 + 1),
    )

    expect(screen.getByText(/This type of file is not possible/)).toBeInTheDocument()
    expect(screen.getByText('This file is larger than 10 MB.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove clip.mp4' }))
    expect(screen.queryByText('clip.mp4')).not.toBeInTheDocument()

    await press('Send report')
    await heading('FO-7')
    expect(reports).toHaveLength(1)
    expect(uploads).toHaveLength(0)
  })

  it('keeps the chosen photos when the report is refused', async () => {
    answerPost('/complaints', () =>
      refusal(422, 'VALIDATION_ERROR', {}, 'Something is wrong with the report.'),
    )
    const uploads = answerUpload('/complaints/:id/files', () => saved())
    await fillReport()
    await chooseFiles(photo())
    await press('Send report')

    expect(await screen.findByText('Something is wrong with the report.')).toBeInTheDocument()
    expect(screen.getByText('leak.jpg')).toBeInTheDocument()
    expect(uploads).toHaveLength(0)
  })
})

describe('the photos and files of a complaint', () => {
  it('shows each one, with a picture and a useful text', async () => {
    answerGet('/complaints/:id/files', () =>
      Response.json({
        items: [
          savedFile({ description: 'The wet floor' }),
          savedFile({
            id: 'f2',
            type: 'document',
            content_type: 'application/pdf',
            file_name: 'invoice.pdf',
            has_preview: false,
            used_for: 'note',
          }),
        ],
      }),
    )
    const previews = answerGet(
      '/files/:id/content',
      () => new Response(new Blob(['jpeg']), { headers: { 'Content-Type': 'image/jpeg' } }),
    )
    openAs(PAGE)

    const region = within(await screen.findByRole('region', { name: 'Photos and files' }))
    expect(await region.findByRole('img', { name: 'Photo leak.jpg: The wet floor' })).toBeVisible()
    expect(region.getByText('invoice.pdf')).toBeInTheDocument()
    expect(region.getByText(/With added details/)).toBeInTheDocument()
    // A customer sees only their own side, so it does not say who sent it.
    expect(region.queryByText(/From the customer/)).not.toBeInTheDocument()
    expect(previews).toHaveLength(1)
    expect(new URL(previews[0]!.url).searchParams.get('preview')).toBe('true')
  })

  it('says why a file cannot be opened, and offers nothing to press', async () => {
    const document = { type: 'document', has_preview: false } as const
    answerGet('/complaints/:id/files', () =>
      Response.json({
        items: [
          savedFile({ ...document, id: 'f1', file_name: 'new.pdf', state: 'checking' }),
          savedFile({
            ...document,
            id: 'f2',
            file_name: 'bad.pdf',
            state: 'refused',
            refusal: 'virus',
          }),
          savedFile({
            ...document,
            id: 'f3',
            file_name: 'gone.pdf',
            state: 'refused',
            refusal: 'file_missing',
          }),
          savedFile({
            ...document,
            id: 'f5',
            file_name: 'locked.pdf',
            state: 'refused',
            refusal: 'encrypted',
          }),
          savedFile({ ...document, id: 'f4', file_name: 'good.pdf' }),
        ],
      }),
    )
    openAs(PAGE)

    const region = within(await screen.findByRole('region', { name: 'Photos and files' }))
    expect(await region.findByText(/Being checked for viruses/)).toBeInTheDocument()
    expect(region.getByText(/the virus check found something/)).toBeInTheDocument()
    expect(region.getByText(/Send it again if it is needed/)).toBeInTheDocument()
    expect(region.getByText(/this PDF is protected.*without protection/)).toBeInTheDocument()
    expect(region.getAllByRole('button', { name: /^Save/ })).toHaveLength(1)
    expect(region.getByRole('button', { name: 'Save good.pdf' })).toBeInTheDocument()
  })

  it('looks again only while a file is being checked', () => {
    const now = Date.parse('2026-12-26T12:00:00Z')
    const sent = (created_at: string) => savedFile({ state: 'checking', created_at })
    expect(nextLook(undefined, now)).toBe(false)
    expect(nextLook([savedFile(), savedFile({ state: 'refused' })], now)).toBe(false)
    expect(nextLook([sent('2026-12-26T11:59:30Z')], now)).toBe(5_000)
    expect(nextLook([sent('2026-12-20T12:00:00Z')], now)).toBe(60_000)
  })

  it('says when there are none', async () => {
    openAs(PAGE)
    expect(await screen.findByText('No photos or files yet.')).toBeInTheDocument()
  })

  it('says when the list cannot be loaded', async () => {
    answerGet('/complaints/:id/files', () => refusal(500, 'INTERNAL_ERROR'))
    openAs(PAGE)
    const region = within(await screen.findByRole('region', { name: 'Photos and files' }))
    expect(await region.findByText('This could not be loaded')).toBeInTheDocument()
  })

  it('adds photos only when the backend allows it', async () => {
    current = complaint({ allowed_actions: ['add_note'] })
    openAs(PAGE)
    await heading('FO-7')
    expect(screen.queryByRole('button', { name: 'Add photos and files' })).not.toBeInTheDocument()
  })

  it('adds photos to the complaint at once', async () => {
    const uploads = answerUpload('/complaints/:id/files', () => saved())
    openAs(PAGE)
    await userEvent.click(await screen.findByRole('button', { name: 'Add photos and files' }))
    await chooseFiles(photo())

    expect(await dialog().findByText('1 of 1 sent.')).toBeInTheDocument()
    expect(uploads).toEqual([expect.objectContaining({ name: 'leak.jpg', draft: 'false' })])
    await send('Done')
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })
})

describe('photos with a form', () => {
  it('sends them as drafts, and names them in the note', async () => {
    let finish: (response: Response) => void = () => {}
    const uploads = answerUpload(
      '/complaints/:id/files',
      () => new Promise<Response>((resolve) => (finish = resolve)),
    )
    const notes = answerPost('/complaints/:id/notes', () =>
      Response.json(
        { note_id: 'n1', body: 'Look.', author_name: 'Sam Lee', created_at: '2026-12-01' },
        { status: 201 },
      ),
    )
    openAs(PAGE)
    await userEvent.click(await screen.findByRole('button', { name: 'Add details' }))
    await userEvent.type(dialog().getByRole('textbox'), 'Look.')
    await chooseFiles(photo())

    expect(await dialog().findByText(/Wait until your photos and files are sent/)).toBeVisible()
    expect(dialog().getByRole('button', { name: 'Add details' })).toBeDisabled()
    await waitFor(() => expect(uploads).toHaveLength(1))
    finish(Response.json(savedFile({ id: 'draft-1', used_for: null }), { status: 201 }))

    await waitFor(() => expect(dialog().getByRole('button', { name: 'Add details' })).toBeEnabled())
    await send('Add details')

    await waitFor(() => expect(notes).toHaveLength(1))
    expect(uploads[0]!.draft).toBe('true')
    expect(notes[0]!.body).toEqual({ body: 'Look.', evidence_ids: ['draft-1'] })
  })

  it('keeps the text and the photos after a conflict', async () => {
    current = complaint({
      status: 'completed',
      allowed_actions: ['reopen'],
      reopen_deadline: '2026-12-30T00:00:00Z',
    })
    answerUpload('/complaints/:id/files', () => saved({ id: 'draft-2', used_for: null }))
    const sent = answerPost('/complaints/:id/reopen', () =>
      refusal(409, 'STALE_VERSION', { current_version: 4 }),
    )
    openAs(PAGE)
    await screen.findByRole('button', { name: 'Reopen' })
    await press('Reopen')
    await userEvent.type(dialog().getByRole('textbox'), 'It is back.')
    await chooseFiles(photo())
    await dialog().findByText('1 of 1 sent.')
    await send('Reopen')

    expect(await dialog().findByText(/Someone else changed this/)).toBeInTheDocument()
    expect(dialog().getByRole('textbox')).toHaveValue('It is back.')
    expect(dialog().getByText('leak.jpg')).toBeInTheDocument()
    expect(sent[0]!.body).toEqual({
      reason: 'It is back.',
      expected_version: 3,
      evidence_ids: ['draft-2'],
    })
  })

  it('does not send a form while a photo failed', async () => {
    answerUpload('/complaints/:id/files', () =>
      refusal(422, 'FILE_TYPE_NOT_ALLOWED', {}, 'Use a photo or a PDF file.'),
    )
    const notes = answerPost('/complaints/:id/notes', () => Response.json({}, { status: 201 }))
    openAs(PAGE)
    await userEvent.click(await screen.findByRole('button', { name: 'Add details' }))
    await userEvent.type(dialog().getByRole('textbox'), 'Look.')
    await chooseFiles(photo('fake.jpg'))

    expect(await dialog().findByText('Use a photo or a PDF file.')).toBeInTheDocument()
    expect(dialog().getByText(/Try them again, or remove them/)).toBeInTheDocument()
    // Sending the same file again cannot help.
    expect(dialog().queryByRole('button', { name: /^Try again/ })).not.toBeInTheDocument()
    expect(dialog().getByRole('button', { name: 'Add details' })).toBeDisabled()

    await userEvent.click(dialog().getByRole('button', { name: 'Remove fake.jpg' }))
    await send('Add details')
    await waitFor(() => expect(notes).toHaveLength(1))
    expect(notes[0]!.body).toEqual({ body: 'Look.', evidence_ids: [] })
  })
})
