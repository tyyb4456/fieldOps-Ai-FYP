import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { openAsAdmin, emptyAdmin } from '@/test/admin'
import {
  complaint,
  completionReport,
  emptyLists,
  heading,
  ID,
  openAs,
  savedFile,
} from '@/test/customer'
import { answerGet } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

const reports = (...items: ReturnType<typeof completionReport>[]) =>
  answerGet('/complaints/:id/reports', () => Response.json({ items }))
const region = (name: string) => screen.findByRole('region', { name })

beforeEach(() => {
  emptyLists()
  answerGet('/complaints/:id', () =>
    Response.json(complaint({ status: 'awaiting_customer_confirmation' })),
  )
  answerGet('/files/:id/content', () => new Response(new Blob(['x'])))
})

it('the customer reads what was done, with what the technician shared', async () => {
  const shared = savedFile({ id: 'f-2', by: 'technician', file_name: 'after.jpg' })
  reports(completionReport({ files: [shared], observations: ['It is dry.'] }))
  answerGet('/complaints/:id/files', () => Response.json({ items: [savedFile(), shared] }))
  openAs(`/customer/complaints/${ID}`)

  const done = await region('What we did')
  expect(done).toHaveTextContent('ResultFixed')
  expect(done).toHaveTextContent('Work doneChanged the seal.Parts usedSeal 12 mm')
  expect(done).toHaveTextContent('What was seenIt is dry.')
  expect(await within(done).findByText('after.jpg')).toBeInTheDocument()
  // Not a second time with the customer's own files.
  const own = await region('Photos and files')
  expect(await within(own).findByText('leak.jpg')).toBeInTheDocument()
  expect(within(own).queryByText('after.jpg')).not.toBeInTheDocument()
})

it('without a report, nothing is said about it', async () => {
  openAs(`/customer/complaints/${ID}`)
  await heading('FO-7')
  await screen.findByText('No photos or files yet.')
  expect(screen.queryByRole('region', { name: 'What we did' })).not.toBeInTheDocument()
})

it('one report has a page of its own for printing', async () => {
  const print = vi.spyOn(window, 'print').mockImplementation(() => undefined)
  reports(
    completionReport({ report_id: 'cr-2', work_performed: ['Changed the pump.'] }),
    completionReport(),
  )
  openAs(`/customer/complaints/${ID}`)
  const [, older] = within(await region('What we did')).getAllByRole('link', {
    name: 'Open to print or save',
  })
  await userEvent.click(older!)

  await heading('What we did · FO-7')
  const page = screen.getByRole('main')
  expect(page).toHaveTextContent('Acme Service')
  expect(page).toHaveTextContent('ReferenceFO-7EquipmentWater pump')
  expect(page).toHaveTextContent('Changed the seal.')
  expect(page).not.toHaveTextContent('Changed the pump.')
  await userEvent.click(screen.getByRole('button', { name: 'Print or save as PDF' }))
  expect(print).toHaveBeenCalledOnce()
})

it('says so when there is no such report', async () => {
  openAs(`/customer/complaints/${ID}/reports/other`)
  expect(await screen.findByText('There is no such report.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Print/ })).not.toBeInTheDocument()
})

it('an admin sees it too, and whether the customer sees it already', async () => {
  emptyAdmin()
  reports(completionReport({ finished_at: null }))
  openAsAdmin(`/admin/complaints/${ID}`)
  const seen = await region('What the customer sees of the work')
  expect(seen).toHaveTextContent('Changed the seal.')
  expect(seen).toHaveTextContent('The customer does not see this')
  await waitFor(() => expect(within(seen).queryByRole('link')).not.toBeInTheDocument())
})
