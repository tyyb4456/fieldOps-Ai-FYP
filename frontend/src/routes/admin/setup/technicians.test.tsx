import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Technician } from '@/features/admin/setup/queries'
import type { Me } from '@/features/identity/use-me'
import {
  listedTechnician,
  openSetup,
  saved,
  skill,
  someSetup,
  technician,
  timeOff,
  timeOffPage,
} from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { choose, dialog, field, fill, isClosed, press, send } from '@/test/dialog'
import {
  answerDelete,
  answerGet,
  answerPatch,
  answerPost,
  answerPut,
  page,
  refusal,
} from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. A test changes it like another person would. */
let current: Technician

beforeEach(() => {
  someSetup()
  current = technician()
  answerGet('/admin/technicians/:id', () => Response.json(current))
})

async function show(change: Partial<Technician> = {}, permissions?: Me['permissions']) {
  current = technician(change)
  openSetup('/technicians/t1', permissions)
  await heading('Amir Raza')
}

const region = (name: string) => screen.getByRole('region', { name })
const stale = () => refusal(409, 'STALE_VERSION', { current_version: 8 })

describe('the list', () => {
  it('shows what is missing and who can sign in', async () => {
    answerGet('/admin/technicians', () =>
      page([
        listedTechnician({ warnings: ['no_skills', 'no_regions'], invitation_status: 'failed' }),
      ]),
    )
    openSetup('/technicians')
    const link = await screen.findByRole('link', { name: 'Amir Raza' })
    expect(link).toHaveAttribute('href', '/admin/setup/technicians/t1')
    const list = within(screen.getByRole('list', { name: 'Technicians' }))
    expect(list.getByText('No skills')).toBeVisible()
    expect(list.getByText('No region')).toBeVisible()
    expect(list.getByText(/Invitation could not be sent/)).toBeVisible()
  })

  it('a link from the setup home sets the filter, and the others are added', async () => {
    const requests = answerGet('/admin/technicians', () => page([]))
    openSetup('/technicians?warning=no_work_hours')
    await screen.findByText('Nothing was found')
    expect(screen.getByLabelText('Missing')).toHaveDisplayValue('No work hours')

    await userEvent.selectOptions(screen.getByLabelText('Sign-in'), 'Not invited yet')
    await userEvent.selectOptions(screen.getByLabelText('Skill'), 'Pumps')
    await userEvent.selectOptions(screen.getByLabelText('Region'), 'South district')

    await waitFor(() =>
      expect(Object.fromEntries(new URL(requests.at(-1)!.url).searchParams)).toEqual({
        status: 'active',
        warning: 'no_work_hours',
        invitation_status: 'not_invited',
        skill: 'k1',
        region: 'g2',
      }),
    )
  })

  it('says when there is nobody yet, and when it could not be loaded', async () => {
    answerGet('/admin/technicians', () => page([]))
    const { unmount } = openSetup('/technicians')
    expect(await screen.findByText('There are no technicians yet')).toBeVisible()
    unmount()
    answerGet('/admin/technicians', () => refusal(403, 'FORBIDDEN'))
    openSetup('/technicians')
    expect(await screen.findByRole('alert')).toBeVisible()
  })

  it('adds a technician and opens the page with the next steps', async () => {
    const sent = answerPost('/admin/technicians', () =>
      saved({ id: 't1', change: 'created', warnings: ['person_details_kept'] }),
    )
    openSetup('/technicians')
    await screen.findByRole('link', { name: 'Amir Raza' })
    await press('Add technician')

    await send('Add')
    expect(await dialog().findByText('Write an email address.')).toBeVisible()
    await fill('Name', 'Amir Raza')
    await fill('Email', 'amir@example.test')
    await fill('Employee reference', 'T-1')
    await fill(/Most open jobs/, 'many')
    await send('Add')
    expect(await dialog().findByText('Write a whole number, or nothing.')).toBeVisible()
    expect(sent).toHaveLength(0)

    await fill(/Most open jobs/, '4')
    await send('Add')
    await heading('Amir Raza')
    expect(sent[0]!.body).toEqual({
      name: 'Amir Raza',
      email: 'amir@example.test',
      employee_ref: 'T-1',
      max_active_jobs: 4,
    })
    // The warning of the backend in plain words.
    expect(await screen.findByText(/Name and phone stay as they were/)).toBeVisible()
  })

  it('shows the error of the backend at its field, and keeps the text', async () => {
    answerPost('/admin/technicians', () =>
      refusal(422, 'VALIDATION_ERROR', {
        fields: [{ field: 'time_zone', problem: 'There is no such time zone.' }],
      }),
    )
    openSetup('/technicians')
    await screen.findByRole('link', { name: 'Amir Raza' })
    await press('Add technician')
    await fill('Name', 'New Person')
    await fill('Email', 'new@example.test')
    await fill('Employee reference', 'T-9')
    await fill(/Time zone/, 'Mars/Base')
    await send('Add')

    await waitFor(() => expect(field(/Time zone/)).toBeInvalid())
    expect(dialog().getByText('There is no such time zone.')).toBeVisible()
    expect(field('Name')).toHaveValue('New Person')
  })
})

describe('the details', () => {
  it('shows skills with their end, regions, and a night shift as one line', async () => {
    await show()
    expect(region('Skills')).toHaveTextContent('Pumpsexpert, valid until 1 Mar 2027')
    expect(region('Regions')).toHaveTextContent('North district')
    const week = region('Work hours')
    expect(week).toHaveTextContent('Monday08:00 – 12:00, 13:00 – 17:00')
    expect(week).toHaveTextContent('Tuesday22:00 – 06:00 (next day)')
    expect(week).toHaveTextContent('Wednesdayoff')
  })

  it('can only be read without the permission to change', async () => {
    await show({}, ['setup:read'])
    await screen.findByText('There is no time off.')
    expect(within(screen.getByRole('main')).queryByRole('button')).not.toBeInTheDocument()
  })

  it('an unknown technician says so', async () => {
    answerGet('/admin/technicians/:id', () => refusal(404, 'NOT_FOUND'))
    openSetup('/technicians/t9')
    expect(await screen.findByRole('alert')).toBeVisible()
  })

  it('changes only what was typed, also after a conflict', async () => {
    const sent = answerPatch('/admin/technicians/:id', ({ body }) =>
      body.expected_version === 7 ? stale() : saved(),
    )
    await show()
    await press('Change the profile')
    await fill(/Most open jobs/, '')
    await fill(/Phone/, '123')

    current = technician({ version: 8, employee_ref: 'T-100' })
    await send('Save')
    const latest = within(await dialog().findByRole('region', { name: 'Saved now' }))
    expect(await latest.findByText('Employee reference: T-100')).toBeVisible()
    expect(field(/Phone/)).toHaveValue('123')

    await send('Save')
    await isClosed()
    expect(sent.map(({ body }) => body)).toEqual([
      { expected_version: 7, phone: '123', max_active_jobs: null },
      { expected_version: 8, phone: '123', max_active_jobs: null },
    ])
  })

  it('does not change the name of somebody who looks after it themselves', async () => {
    await show({ can_edit_person: false })
    await press('Change the profile')
    expect(dialog().getByText(/Name and phone belong to the person/)).toBeVisible()
    expect(dialog().queryByLabelText('Name')).not.toBeInTheDocument()
  })

  it('changes skills with a level and an end', async () => {
    const sent = answerPut('/admin/technicians/:id/skills', () => saved())
    await show()
    await press('Change the skills')

    await dialog().findByLabelText('Add a skill')
    expect(dialog().queryByRole('option', { name: 'Old skill' })).not.toBeInTheDocument()
    await choose('Add a skill', 'Electrical work')
    await choose('Level of Electrical work', 'basic')
    await fill('Valid until: Electrical work', '2027-06-30')
    await send('Remove Pumps')
    await send('Save')
    await isClosed()

    expect(sent[0]!.body).toEqual({
      expected_version: 7,
      skills: [{ skill_id: 'k2', proficiency: 'basic', valid_until: '2027-06-30' }],
    })
  })

  it('shows the skills that somebody else saved, and keeps the chosen ones', async () => {
    const sent = answerPut('/admin/technicians/:id/skills', ({ body }) =>
      body.expected_version === 7 ? stale() : saved(),
    )
    await show()
    await press('Change the skills')
    await dialog().findByLabelText('Add a skill')
    await choose('Add a skill', 'Electrical work')

    current = technician({ version: 8, skills: [] })
    await send('Save')
    const latest = within(await dialog().findByRole('region', { name: 'Saved now' }))
    expect(await latest.findByText('Skills: none')).toBeVisible()
    expect(dialog().getByLabelText('Level of Electrical work')).toBeVisible()
    await send('Save')
    await isClosed()
    expect(sent[1]!.body.skills).toHaveLength(2)
  })

  it('skills that were switched off stay where they are used', async () => {
    answerGet('/admin/skills', () => page([skill({ active: false })]))
    await show()
    await press('Change the skills')
    expect(dialog().getByLabelText('Level of Pumps')).toHaveDisplayValue('expert')
  })

  it('changes regions', async () => {
    const sent = answerPut('/admin/technicians/:id/regions', () => saved())
    await show()
    await press('Change the regions')
    await userEvent.click(await dialog().findByRole('checkbox', { name: 'South district' }))
    await userEvent.click(dialog().getByRole('checkbox', { name: 'North district' }))
    await send('Save')
    await isClosed()
    expect(sent[0]!.body).toEqual({ expected_version: 7, regions: [{ region_id: 'g2' }] })
  })

  it('changes work hours with several rows a day and a night shift', async () => {
    const sent = answerPut('/admin/technicians/:id/work-hours', () => saved())
    await show()
    await press('Change the work hours')

    await send('Remove Monday, 2')
    await send('Add hours on Friday')
    // Like the day before that has hours. Then only the end is different.
    expect(field('Friday: from')).toHaveValue('22:00')
    await fill('Friday: until', '02:00')
    await send('Add hours on Friday')
    await send('Save')
    expect(await dialog().findByText('Choose both times.')).toBeVisible()
    expect(sent).toHaveLength(0)

    await fill('Friday, 2: from', '08:00')
    await fill('Friday, 2: until', '10:00')
    await send('Save')
    await isClosed()
    const { work_hours, expected_version } = sent[0]!.body
    expect(expected_version).toBe(7)
    expect(work_hours).toHaveLength(6)
    expect(work_hours).toEqual(
      expect.arrayContaining([
        { weekday: 1, start_time: '08:00', end_time: '12:00' },
        { weekday: 2, start_time: '22:00', end_time: '00:00' },
        { weekday: 3, start_time: '00:00', end_time: '06:00' },
        { weekday: 5, start_time: '08:00', end_time: '10:00' },
        { weekday: 5, start_time: '22:00', end_time: '00:00' },
        { weekday: 6, start_time: '00:00', end_time: '02:00' },
      ]),
    )
  })

  it('a refused week stays in the form', async () => {
    answerPut('/admin/technicians/:id/work-hours', () =>
      refusal(422, 'VALIDATION_ERROR', {
        fields: [{ field: 'work_hours', problem: 'Monday has hours that overlap.' }],
      }),
    )
    await show()
    await press('Change the work hours')
    await fill('Monday, 2: from', '11:00')
    await send('Save')
    expect(await dialog().findByText(/overlap/)).toBeVisible()
    expect(field('Monday, 2: from')).toHaveValue('11:00')
  })
})

describe('switching off', () => {
  it('asks, and then offers to switch on again', async () => {
    const sent = answerPatch('/admin/technicians/:id', () => {
      current = technician({ status: 'inactive', version: 8 })
      return saved()
    })
    await show()
    await press('Switch off technician')
    await fill(/Why/, 'Left the company')
    await send('Switch off')

    expect(await screen.findByText('Amir Raza is switched off.')).toBeVisible()
    expect(sent[0]!.body).toEqual({
      expected_version: 7,
      status: 'inactive',
      reason: 'Left the company',
    })
    expect(await screen.findByRole('button', { name: 'Switch on again' })).toBeVisible()
  })

  it('with open jobs it shows which ones, and no button', async () => {
    await show({ open_work_orders: ['WO-3', 'WO-5'] })
    const off = within(region('Switch off'))
    expect(off.getByText(/WO-3, WO-5/)).toBeVisible()
    expect(off.queryByRole('button')).not.toBeInTheDocument()
  })

  it('when a job came in the meantime, the dialog names it and keeps the text', async () => {
    answerPatch('/admin/technicians/:id', () => {
      current = technician({ open_work_orders: ['WO-9'] })
      return refusal(409, 'TECHNICIAN_HAS_OPEN_ASSIGNMENTS', { work_orders: ['WO-9'] })
    })
    await show()
    await press('Switch off technician')
    await fill(/Why/, 'Left the company')
    await send('Switch off')

    expect(await dialog().findByText('Amir Raza has open jobs: WO-9')).toBeVisible()
    expect(field(/Why/)).toHaveValue('Left the company')
    expect(dialog().getByRole('button', { name: 'Switch off' })).toBeDisabled()
  })
})

describe('time off', () => {
  it('is on the clock of the technician', async () => {
    answerGet('/admin/technicians/:id/time-off', () =>
      timeOffPage([
        timeOff({ note: 'Family' }),
        timeOff({ id: 'o2', cancelled_at: '2026-12-10T10:00:00Z', can_cancel: false }),
      ]),
    )
    await show()
    const list = within(await screen.findByRole('list', { name: 'Time off' }))
    expect(list.getAllByText('21 Dec 2026 – 22 Dec 2026')).toHaveLength(2)
    expect(list.getByText('Family')).toBeVisible()
    expect(list.getByText('Cancelled')).toBeVisible()
    expect(list.getAllByRole('button')).toHaveLength(1)
  })

  it('adds whole days', async () => {
    const sent = answerPost('/admin/technicians/:id/time-off', () =>
      Response.json(timeOff(), { status: 201 }),
    )
    await show()
    await userEvent.click(await screen.findByRole('button', { name: 'Add time off' }))
    await send('Add')
    expect(await dialog().findAllByText('Choose a day.')).toHaveLength(2)

    await fill('First day', '2026-12-21')
    expect(field('Last day')).toHaveValue('2026-12-21')
    await fill('Last day', '2026-12-20')
    await send('Add')
    expect(await dialog().findByText('The last day is before the first one.')).toBeVisible()
    await fill('Last day', '2026-12-22')
    await send('Add')
    await isClosed()
    expect(sent[0]!.body).toEqual({
      kind: 'leave',
      note: null,
      starts_at: '2026-12-20T19:00:00.000Z',
      ends_at: '2026-12-22T19:00:00.000Z',
    })
  })

  it('adds only some hours', async () => {
    const sent = answerPost('/admin/technicians/:id/time-off', () =>
      Response.json(timeOff(), { status: 201 }),
    )
    await show()
    await userEvent.click(await screen.findByRole('button', { name: 'Add time off' }))
    await choose('What is it?', 'Training')
    await userEvent.click(field('Only some hours'))
    await fill('First day', '2026-12-21')
    await send('Add')
    expect(await dialog().findAllByText('Choose a time.')).toHaveLength(2)
    await fill('From', '09:00')
    await fill('Until', '12:30')
    await fill(/Note/, 'Course')
    await send('Add')
    await isClosed()
    expect(sent[0]!.body).toEqual({
      kind: 'training',
      note: 'Course',
      starts_at: '2026-12-21T04:00:00.000Z',
      ends_at: '2026-12-21T07:30:00.000Z',
    })
  })

  it('cancels it', async () => {
    let entries = [timeOff()]
    answerGet('/admin/technicians/:id/time-off', () => timeOffPage(entries))
    const sent = answerDelete('/admin/technicians/:id/time-off/:entry')
    await show()
    const button = { name: 'Cancel 21 Dec 2026 – 22 Dec 2026' }
    await userEvent.click(await screen.findByRole('button', button))
    entries = [timeOff({ cancelled_at: '2026-12-10T10:00:00Z', can_cancel: false })]
    await send('Cancel time off')

    expect(await screen.findByText('The time off was cancelled.')).toBeVisible()
    await isClosed()
    expect(sent).toEqual(['/api/v1/admin/technicians/t1/time-off/o1'])
    expect(await screen.findByText('Cancelled')).toBeVisible()
    expect(screen.queryByRole('button', button)).not.toBeInTheDocument()
  })
})
