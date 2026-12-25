import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Document } from '@/features/admin/knowledge/queries'
import { openAsAdmin } from '@/test/admin'
import { heading } from '@/test/customer'
import { press } from '@/test/dialog'
import { document, version, waiting, withoutScanner } from '@/test/knowledge'
import { answerGet, answerPost, answerUpload, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. */
let shown: Document
let lists: Request[]

beforeEach(() => {
  shown = document()
  lists = answerGet('/knowledge/documents', () => page([shown]))
  answerGet('/knowledge/documents/:id', () => Response.json(shown))
})

const PDF = new File(['%PDF-1.7 %%EOF'], 'pump.pdf', { type: 'application/pdf' })
const choose = (file = PDF) => userEvent.upload(screen.getByLabelText('PDF file'), file)
const type = (label: string | RegExp, text: string) =>
  userEvent.type(screen.getByLabelText(label), text)
const saved = () =>
  Response.json({ document_id: 'd1', version_id: 'v1', operation_id: 'o1' }, { status: 201 })

describe('the list', () => {
  it('shows every document with its state, and opens it', async () => {
    shown = document({ versions: [withoutScanner] })
    openAsAdmin('/admin/knowledge')
    await heading('Knowledge')

    const list = await screen.findByRole('list', { name: 'Documents' })
    expect(list).toHaveTextContent('Check did not work')
    expect(list).toHaveTextContent('Acme P-1')
    await userEvent.click(within(list).getByRole('link', { name: shown.title }))
    await heading(shown.title)
  })

  it('filters by what the address says', async () => {
    openAsAdmin('/admin/knowledge?status=rejected&kind=nonsense')
    await heading('Knowledge')
    await userEvent.selectOptions(await screen.findByLabelText('For'), 'Customers too')

    await waitFor(() => {
      const { searchParams } = new URL(lists.at(-1)!.url)
      expect(searchParams.get('status')).toBe('rejected')
      expect(searchParams.get('audience')).toBe('customer')
      expect(searchParams.has('doc_type')).toBe(false)
    })
  })
})

describe('adding a document', () => {
  it('sends the file with its details, and opens the document', async () => {
    const sent = answerUpload('/knowledge/documents', saved)
    openAsAdmin('/admin/knowledge/new')
    await heading('Add a document')
    await choose()
    await type('Title', ' Pump manual ')
    await type(/^Revision/, 'Rev. A')
    await userEvent.click(screen.getByLabelText(/^Customers too/))
    await press('Add a model')
    await type('Manufacturer', 'Acme')
    await type('Model', 'P-1')
    await press('Upload and check')

    await heading(shown.title)
    expect(sent).toHaveLength(1)
    expect(sent[0]).toMatchObject({
      name: 'pump.pdf',
      details: {
        title: 'Pump manual',
        doc_type: 'manual',
        publisher: null,
        revision: 'Rev. A',
        language: 'en',
        audience: 'customer',
        equipment: [{ manufacturer: 'Acme', model: 'P-1' }],
      },
    })
    expect(sent[0]!.key).toBeTruthy()
  })

  it('is for technicians unless somebody chooses otherwise', async () => {
    openAsAdmin('/admin/knowledge/new')
    await heading('Add a document')
    expect(screen.getByLabelText(/^Technicians and admins/)).toBeChecked()
  })

  it('names everything that is missing before it sends', async () => {
    const sent = answerUpload('/knowledge/documents', saved)
    openAsAdmin('/admin/knowledge/new')
    await heading('Add a document')
    await press('Add a model')
    await press('Upload and check')

    expect(await screen.findByText('Choose a file first.')).toBeInTheDocument()
    expect(await screen.findByText('Give the document a title.')).toBeInTheDocument()
    expect(screen.getByText('Name the model.')).toBeInTheDocument()
    expect(sent).toHaveLength(0)
  })

  it('refuses another kind of file at once', async () => {
    openAsAdmin('/admin/knowledge/new')
    await heading('Add a document')
    const user = userEvent.setup({ applyAccept: false })
    await user.upload(screen.getByLabelText('PDF file'), new File(['x'], 'a.docx'))
    expect(await screen.findByText('Only PDF files can be added.')).toBeInTheDocument()
  })

  it('leads to the document that has the same file', async () => {
    answerUpload('/knowledge/documents', () =>
      refusal(409, 'DUPLICATE_DOCUMENT', { document_id: 'd1' }, 'This file was uploaded before.'),
    )
    openAsAdmin('/admin/knowledge/new')
    await heading('Add a document')
    await choose()
    await type('Title', 'Again')
    await press('Upload and check')

    expect(await screen.findByRole('alert')).toHaveTextContent('This file was uploaded before.')
    expect(screen.getByLabelText('Title')).toHaveValue('Again')
    await userEvent.click(screen.getByRole('link', { name: 'Show that document' }))
    await heading(shown.title)
  })
})

describe('one document', () => {
  const open = async () => {
    openAsAdmin('/admin/knowledge/d1')
    await heading(shown.title)
    return screen.findByRole('list', { name: 'Versions' })
  }

  it('shows the result by itself when the check is done', async () => {
    shown = document({ versions: [waiting] })
    const versions = await open()
    expect(versions).toHaveTextContent('Waiting for the check')

    shown = document({ versions: [version()] })
    await waitFor(() => expect(versions).toHaveTextContent('Checked'), { timeout: 5000 })
    expect(versions).toHaveTextContent('44 pages')
    expect(versions).toHaveTextContent('It cannot be searched yet.')
  })

  it('says why a file was refused', async () => {
    shown = document({
      versions: [version({ status: 'rejected', refusal: 'password', page_count: null })],
    })
    const versions = await open()
    expect(versions).toHaveTextContent('Refused')
    expect(versions).toHaveTextContent('protected by a password')
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument()
  })

  it('checks a file again after a check that did not work', async () => {
    shown = document({ versions: [withoutScanner] })
    const asked = answerPost('/knowledge/documents/d1/versions/v1/check', () => {
      shown = document({ versions: [waiting] })
      return saved()
    })
    const versions = await open()
    expect(versions).toHaveTextContent('No virus scanner is available')
    await press('Check again')

    await waitFor(() => expect(versions).toHaveTextContent('Waiting for the check'))
    expect(asked).toHaveLength(1)
  })

  it('takes a newer version', async () => {
    const sent = answerUpload('/knowledge/documents/d1/versions', saved)
    await open()
    await userEvent.click(screen.getByRole('link', { name: 'Upload a new version' }))
    await heading('Upload a new version')
    await screen.findByLabelText('PDF file')
    await choose()
    await type(/^Revision/, 'Rev. B')
    await press('Upload and check')

    await heading(shown.title)
    expect(sent[0]).toMatchObject({ name: 'pump.pdf', details: { revision: 'Rev. B' } })
  })
})
