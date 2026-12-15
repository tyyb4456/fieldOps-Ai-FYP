import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { WorkOrder } from '@/features/work-orders/queries'
import { emptyAdmin, JOB_ID, openAsAdmin } from '@/test/admin'
import { complaint, heading, ID, savedFile } from '@/test/customer'
import { answerGet, answerPost, answerUpload, refusal } from '@/test/server'
import { emptyTechnician, job, openAsTechnician } from '@/test/technician'

vi.mock('@clerk/react', () => import('@/test/clerk'))

let current: WorkOrder

const photo = (name = 'pump.jpg') => new File([new Uint8Array(500)], name, { type: 'image/jpeg' })
const chooseFiles = async (...files: File[]) =>
  userEvent.setup({ applyAccept: false }).upload(await screen.findByTestId('choose-files'), files)
const dialog = () => within(screen.getByRole('dialog'))
const press = (name: string) => userEvent.click(screen.getByRole('button', { name }))

const both = () =>
  answerGet('/complaints/:id/files', () =>
    Response.json({
      items: [
        savedFile(),
        savedFile({ id: 'f2', file_name: 'seal.jpg', by: 'technician', used_for: 'job' }),
      ],
    }),
  )
const previews = () =>
  answerGet(
    '/files/:id/content',
    () => new Response(new Blob(['jpeg']), { headers: { 'Content-Type': 'image/jpeg' } }),
  )

describe('a technician', () => {
  beforeEach(() => {
    emptyTechnician()
    current = job({ status: 'in_progress', allowed_actions: ['add_update', 'add_files'] })
    answerGet('/work-orders/:id', () => Response.json(current))
  })

  const show = async () => {
    openAsTechnician(`/technician/jobs/${JOB_ID}`)
    await heading('Job WO-3')
  }

  it('sees who sent each photo', async () => {
    both()
    previews()
    await show()
    const region = within(await screen.findByRole('region', { name: 'Photos and files' }))
    expect(await region.findByRole('img', { name: 'Photo seal.jpg' })).toBeInTheDocument()
    expect(region.getByText(/From the customer/)).toBeInTheDocument()
    expect(region.getByText(/From the technician · From the job/)).toBeInTheDocument()
  })

  it('adds photos to the job', async () => {
    const uploads = answerUpload('/work-orders/:id/files', () =>
      Response.json(savedFile({ by: 'technician', used_for: 'job' }), { status: 201 }),
    )
    await show()
    await press('Add photos and files')
    expect(dialog().getByText(/The customer cannot/)).toBeInTheDocument()
    await chooseFiles(photo())

    expect(await dialog().findByText('1 of 1 sent.')).toBeInTheDocument()
    expect(uploads).toEqual([
      expect.objectContaining({
        path: `/api/v1/work-orders/${JOB_ID}/files`,
        name: 'pump.jpg',
        draft: 'false',
      }),
    ])
  })

  it('cannot add photos when the work is not under way', async () => {
    current = job({ status: 'assigned', allowed_actions: ['start'] })
    await show()
    expect(screen.queryByRole('button', { name: 'Add photos and files' })).not.toBeInTheDocument()
  })

  it('keeps the dialog open with an explanation when the job was closed meanwhile', async () => {
    answerUpload('/work-orders/:id/files', () => {
      current = job({ status: 'pending_report_review', allowed_actions: [] })
      return refusal(409, 'WORK_ORDER_STATE_CONFLICT', {}, 'The work is finished.')
    })
    await show()
    await press('Add photos and files')
    await chooseFiles(photo())

    expect(await dialog().findByText(/The work is finished\. You now see the latest state\./))
    await waitFor(() => expect(dialog().getByText(/cannot be added any more/)).toBeInTheDocument())
    expect(dialog().getByRole('button', { name: 'Choose files' })).toBeDisabled()
  })

  it('names the photos of the report', async () => {
    current = job({ status: 'in_progress', allowed_actions: ['submit_completion', 'add_files'] })
    answerUpload('/work-orders/:id/files', () =>
      Response.json(savedFile({ id: 'r1', by: 'technician', used_for: null }), { status: 201 }),
    )
    const sent = answerPost('/work-orders/:id/completion', () =>
      Response.json(current, { status: 200 }),
    )
    await show()
    await press('Finish and report')
    await userEvent.click(dialog().getByRole('radio', { name: 'Yes, it is fixed' }))
    await userEvent.type(dialog().getByRole('textbox', { name: /What did you do/ }), 'Cleaned.')
    await userEvent.type(dialog().getByRole('textbox', { name: /What did you see/ }), 'Dirt.')
    await chooseFiles(photo())
    await dialog().findByText('1 of 1 sent.')
    await userEvent.click(dialog().getByRole('button', { name: 'Send report' }))

    await waitFor(() => expect(sent).toHaveLength(1))
    expect(sent[0]!.body).toMatchObject({ outcome: 'fixed', evidence_ids: ['r1'] })
  })
})

describe('an admin', () => {
  it('sees every photo and file, and saves one with its own name', async () => {
    emptyAdmin()
    both()
    previews()
    answerGet('/complaints/:id', () => Response.json(complaint({ allowed_actions: [] })))
    openAsAdmin(`/admin/complaints/${ID}`)
    await heading('FO-7')

    const region = within(await screen.findByRole('region', { name: 'Photos and files' }))
    expect(await region.findByRole('img', { name: 'Photo leak.jpg' })).toBeInTheDocument()
    expect(region.getByRole('img', { name: 'Photo seal.jpg' })).toBeInTheDocument()

    const clicked: string[] = []
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.download)
    })
    await userEvent.click(region.getByRole('button', { name: 'Save seal.jpg' }))
    await waitFor(() => expect(clicked).toEqual(['seal.jpg']))
    click.mockRestore()
  })
})
