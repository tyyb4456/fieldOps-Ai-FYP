import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Document } from '@/features/admin/knowledge/queries'
import { openAsAdmin } from '@/test/admin'
import { heading } from '@/test/customer'
import { dialog, field, isClosed, press, send } from '@/test/dialog'
import {
  document,
  inPreparation,
  pageText,
  pdfFile,
  published,
  ready,
  showsPdfs,
  version,
  waiting,
  withoutScanner,
} from '@/test/knowledge'
import {
  answerDelete,
  answerGet,
  answerPatch,
  answerPost,
  answerUpload,
  page,
  refusal,
} from '@/test/server'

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

    shown = document({ versions: [inPreparation] })
    await waitFor(() => expect(versions).toHaveTextContent('Being prepared'), { timeout: 5000 })
    expect(versions).toHaveTextContent('44 pages')
    expect(versions).toHaveTextContent('20 of 44 pages were read')
  })

  it('says why a file was refused', async () => {
    shown = document({
      versions: [version({ status: 'rejected', refusal: 'password', page_count: null })],
    })
    const versions = await open()
    expect(versions).toHaveTextContent('Refused')
    expect(versions).toHaveTextContent('protected by a password')
    expect(screen.queryByRole('button', { name: /^Check again/ })).not.toBeInTheDocument()
  })

  it('checks a file again after a check that did not work', async () => {
    shown = document({ versions: [withoutScanner] })
    const asked = answerPost('/knowledge/documents/d1/versions/v1/check', () => {
      shown = document({ versions: [waiting] })
      return saved()
    })
    const versions = await open()
    expect(versions).toHaveTextContent('No virus scanner is available')
    await press(/^Check again/)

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

describe('publishing', () => {
  const VERSION = '/knowledge/documents/d1/versions/v2'
  const second = (change = {}) => ready({ id: 'v2', number: 2, revision: 'Rev. B', ...change })
  const open = async (...versions: Document['versions']) => {
    shown = document({ versions })
    openAsAdmin('/admin/knowledge/d1')
    await heading(shown.title)
    return screen.findByRole('list', { name: 'Versions' })
  }

  it('says which version it takes the place of', async () => {
    const versions = await open(second(), published())
    const sent = answerPost(`${VERSION}/publish`, () => {
      shown = document({
        versions: [
          published({ id: 'v2', number: 2 }),
          version({ status: 'superseded', allowed_actions: ['prepare', 'revoke'] }),
        ],
      })
      return Response.json(shown)
    })
    expect(versions).toHaveTextContent('Ready to publish')
    await press('Publish Version 2 (Rev. B)')
    expect(screen.getByRole('dialog')).toHaveTextContent('Version 1 will not be found any more.')
    await send('Publish')

    await isClosed()
    expect(sent[0]!.body).toEqual({ accept_warnings: false })
    await waitFor(() => expect(versions).toHaveTextContent('Replaced'))
    expect(screen.queryByRole('button', { name: /^Publish/ })).not.toBeInTheDocument()
  })

  it('names the warnings, and sends that the admin has seen them', async () => {
    const versions = await open(second({ warnings: ['unreadable_signs'] }))
    const sent = answerPost(`${VERSION}/publish`, () => Response.json(shown))
    expect(within(versions).getByRole('list', { name: 'Warnings' })).toHaveTextContent(
      'signs that nobody can search',
    )
    await press(/^Publish/)
    expect(screen.getByRole('dialog')).toHaveTextContent('signs that nobody can search')
    await send('Publish anyway')
    await isClosed()
    expect(sent[0]!.body).toEqual({ accept_warnings: true })
  })

  it('revokes only with a reason', async () => {
    await open(published({ id: 'v2' }))
    const sent = answerPost(`${VERSION}/revoke`, () => {
      shown = document({
        versions: [
          version({
            id: 'v2',
            status: 'revoked',
            revoke_reason: 'Wrong pressure',
            allowed_actions: ['delete_file'],
          }),
        ],
      })
      return Response.json(shown)
    })
    await press(/^Revoke/)
    await send('Revoke')
    expect(await dialog().findByText('Say why it is revoked.')).toBeInTheDocument()
    await userEvent.type(field('Why?'), 'Wrong pressure')
    await send('Revoke')
    await isClosed()
    expect(sent[0]!.body).toEqual({ reason: 'Wrong pressure' })

    const deleted = answerDelete(`${VERSION}/file`)
    expect(await screen.findByText(/Reason: Wrong pressure/)).toBeInTheDocument()
    await press(/^Delete the file/)
    await send('Delete the file')
    await isClosed()
    expect(deleted).toHaveLength(1)
  })

  it('says why a preparation did not work, and starts it again', async () => {
    const versions = await open(
      second({
        is_ready: false,
        allowed_actions: ['prepare', 'revoke'],
        operation: {
          type: 'document_preparation',
          status: 'failed',
          problem: 'embedder_unavailable',
        },
      }),
    )
    const asked = answerPost(`${VERSION}/prepare`, saved)
    expect(versions).toHaveTextContent('Not prepared')
    expect(versions).toHaveTextContent('is not set up on the server')
    await press(/^Prepare again/)
    await waitFor(() => expect(asked).toHaveLength(1))
  })
})

describe('the text of a version', () => {
  it('shows a page, and leads to those with a problem', async () => {
    const asked = answerGet('/knowledge/documents/d1/versions/v1/text', (request) => {
      const number = Number(new URL(request.url).searchParams.get('page'))
      const problems = { pages_with_unreadable_signs: [9], pages_not_read: [12] }
      return Response.json(
        number === 9
          ? pageText({ page: 9, text: '<b>\ue011</b>', problem: 'unreadable_signs', ...problems })
          : pageText({ page: number, ...problems }),
      )
    })
    shown = document({ versions: [ready()] })
    openAsAdmin('/admin/knowledge/d1')
    await heading(shown.title)
    await userEvent.click(await screen.findByRole('link', { name: /^Look at the text/ }))
    await heading('The text as it was read')
    expect(await screen.findByText('# Error codes')).toBeInTheDocument()
    expect(screen.getByText('Page 1 of 44')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('link', { name: 'Page 9' }))
    // Text of a stranger, and never a part of the page.
    expect(await screen.findByText('<b>\ue011</b>')).toBeInTheDocument()
    expect(screen.getByText(/became signs that nobody can search/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Next page' }))
    expect(await screen.findByText('Page 10 of 44')).toBeInTheDocument()
    expect(asked).toHaveLength(3)
  })
})

describe('the original beside the text', () => {
  it('is loaded only when the admin wants it, and follows the page', async () => {
    showsPdfs()
    answerGet('/knowledge/documents/d1/versions/v1/text', (request) =>
      Response.json(pageText({ page: Number(new URL(request.url).searchParams.get('page')) })),
    )
    const asked = answerGet('/knowledge/documents/d1/versions/v1/file', pdfFile)
    openAsAdmin('/admin/knowledge/d1/versions/v1/text?page=3')
    await userEvent.click(await screen.findByRole('button', { name: 'Show the original' }))
    expect(await screen.findByTitle('The document')).toHaveAttribute('src', 'blob:pdf#page=3')
    await userEvent.click(screen.getByRole('link', { name: 'Next page' }))
    await waitFor(() =>
      expect(screen.getByTitle('The document')).toHaveAttribute('src', 'blob:pdf#page=4'),
    )
    expect(asked).toHaveLength(1)
  })
})

describe('editing the details', () => {
  const open = async () => {
    openAsAdmin('/admin/knowledge/d1/edit')
    await heading('Edit the details')
    return screen.findByLabelText('Title')
  }

  it('sends only what changed', async () => {
    const sent = answerPatch('/knowledge/documents/d1', () => Response.json(shown))
    const title = await open()
    expect(title).toHaveValue(shown.title)
    expect(screen.queryByLabelText(/^Revision/)).not.toBeInTheDocument()
    await userEvent.clear(screen.getByLabelText(/^Publisher/))
    await userEvent.click(screen.getByLabelText(/^Customers too/))
    await press('Save')

    await heading(shown.title)
    expect(sent[0]!.body).toEqual({
      expected_version: 1,
      publisher: null,
      audience: 'customer',
    })
  })

  it('shows what somebody else has saved, and keeps what was typed', async () => {
    let answers = 0
    const sent = answerPatch('/knowledge/documents/d1', () => {
      if (answers++ > 0) return Response.json(shown)
      shown = document({ version: 5, language: 'de' })
      return refusal(409, 'STALE_VERSION', { current_version: 5 })
    })
    const title = await open()
    await userEvent.type(title, ' 2')
    await press('Save')
    const latest = await screen.findByRole('region', { name: 'Saved now' })
    await waitFor(() => expect(latest).toHaveTextContent('Language: German'))
    expect(title).toHaveValue('Pump P-1, service manual 2')

    await press('Save')
    await heading(shown.title)
    expect(sent[1]!.body).toEqual({
      expected_version: 5,
      title: 'Pump P-1, service manual 2',
    })
  })
})
