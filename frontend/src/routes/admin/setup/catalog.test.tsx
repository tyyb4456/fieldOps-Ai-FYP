import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { assetType, openSetup, saved, setupStatus, skill, someSetup } from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { dialog, field, isClosed, press, send } from '@/test/dialog'
import { answerGet, answerPatch, answerPost, answerPut, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

beforeEach(someSetup)

describe('the setup home', () => {
  it('is ready, and opens every list', async () => {
    openSetup()
    await heading('Setup')

    expect(await screen.findByRole('region', { name: 'Ready for assignments' })).toBeVisible()
    const data = within(screen.getByRole('region', { name: 'Your data' }))
    expect(data.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/admin/setup/skills',
      '/admin/setup/regions',
      '/admin/setup/asset-types',
      '/admin/setup/technicians',
      '/admin/setup/customers',
      '/admin/setup/assets',
    ])
    expect(data.getByRole('link', { name: /Customers/ })).toHaveTextContent('1 contact person')
  })

  it('every issue opens the list with the right filter', async () => {
    answerGet('/admin/setup/status', () =>
      setupStatus({
        ready_for_assignments: false,
        issues: [
          {
            code: 'NO_SKILLS_DEFINED',
            severity: 'blocker',
            count: 1,
            hint: 'Add skills.',
            screen: 'skills',
          },
          {
            code: 'TECHNICIAN_NO_WORK_HOURS',
            severity: 'warning',
            count: 2,
            hint: 'They get no jobs.',
            screen: 'technicians',
          },
          {
            code: 'CUSTOMER_NO_CONTACTS',
            severity: 'warning',
            count: 1,
            hint: 'Nobody can report.',
            screen: 'customers',
          },
          {
            code: 'INVITES_NOT_SENT',
            severity: 'warning',
            count: 3,
            hint: 'Not invited.',
            screen: 'invitations',
          },
        ],
      }),
    )
    openSetup()

    const blockers = within(await screen.findByRole('region', { name: /Not ready/ }))
    expect(blockers.getByRole('link')).toHaveAttribute('href', '/admin/setup/skills')
    expect(screen.getByRole('link', { name: '2 technicians have no work hours' })).toHaveAttribute(
      'href',
      '/admin/setup/technicians?warning=no_work_hours',
    )
    expect(screen.getByRole('link', { name: '1 customer has no contact person' })).toHaveAttribute(
      'href',
      '/admin/setup/customers?missing=no_contacts',
    )
    // There is no screen for it yet.
    expect(screen.getByText('3 people are not invited to sign in yet')).toBeVisible()
    expect(screen.queryByRole('link', { name: /not invited/ })).not.toBeInTheDocument()
  })

  it('says when it could not be loaded, and an unknown address is not found', async () => {
    answerGet('/admin/setup/status', () => refusal(403, 'FORBIDDEN'))
    const { unmount } = openSetup()
    expect(await screen.findByRole('alert')).toBeVisible()
    unmount()

    openSetup('/nothing')
    await heading('Page not found')
  })
})

describe('skills, regions and equipment types', () => {
  it('searches and filters, and the address keeps it', async () => {
    const requests = answerGet('/admin/skills', (request) =>
      page(new URL(request.url).searchParams.get('q') ? [] : [skill()]),
    )
    openSetup('/skills')
    await screen.findByText('Pumps')
    expect(new URL(requests[0]!.url).searchParams.get('active')).toBe('true')

    await userEvent.type(screen.getByRole('searchbox'), 'abc')
    expect(await screen.findByText('Nothing was found')).toBeVisible()
    await userEvent.selectOptions(screen.getByLabelText('Show'), 'Switched off')

    await waitFor(() => {
      const last = new URL(requests.at(-1)!.url).searchParams
      expect([last.get('q'), last.get('active')]).toEqual(['abc', 'false'])
    })
    expect(window.location.search).toBe('?q=abc&show=off')
  })

  it('an empty list says what to do, and an error can be tried again', async () => {
    answerGet('/admin/regions', () => page([]))
    const { unmount } = openSetup('/regions')
    expect(await screen.findByText('There is nothing here yet')).toBeVisible()
    unmount()

    answerGet('/admin/regions', () => refusal(403, 'FORBIDDEN'))
    openSetup('/regions')
    expect(await screen.findByRole('alert')).toBeVisible()
  })

  it('without the permission to change, there are no buttons', async () => {
    openSetup('/asset-types', ['setup:read'])
    await screen.findByText('Water pump')
    expect(within(screen.getByRole('main')).queryByRole('button')).not.toBeInTheDocument()
  })

  it('adds a skill: says what is missing, what is taken, and then that it worked', async () => {
    let taken = true
    const sent = answerPost('/admin/skills', () => {
      if (!taken) return saved({ change: 'created' })
      return refusal(409, 'CODE_IN_USE', { fields: [{ field: 'code', problem: 'It is in use.' }] })
    })
    openSetup('/skills')
    await screen.findByText('Pumps')
    await press('Add skill')

    await send('Add')
    expect(await dialog().findByText('Write a name.')).toBeVisible()
    expect(dialog().getByText('Write a code.')).toBeVisible()
    expect(sent).toHaveLength(0)

    await userEvent.type(field('Name'), ' Welding ')
    await userEvent.type(field('Code'), 'WELD')
    await send('Add')
    expect(await dialog().findByText(/in use/)).toBeVisible()
    expect(field('Name')).toHaveValue(' Welding ')

    taken = false
    await send('Add')
    expect(await screen.findByText('It was added.')).toBeVisible()
    expect(sent.at(-1)!.body).toEqual({ code: 'WELD', name: 'Welding' })
    expect(sent.at(-1)!.key).toBeTruthy()
    await isClosed()
  })

  it('after a conflict it shows the new state, keeps the text, and can be sent again', async () => {
    const versions: unknown[] = []
    answerPatch('/admin/skills/:id', ({ body }) => {
      versions.push(body.expected_version)
      if (body.expected_version === 1) return refusal(409, 'STALE_VERSION', { current_version: 2 })
      return saved()
    })
    openSetup('/skills')
    await screen.findByText('Pumps')
    await press('Change Pumps')
    await userEvent.type(field(/Description/), 'All kinds')

    answerGet('/admin/skills', () => page([skill({ name: 'Water pumps', version: 2 })]))
    await send('Save')

    const latest = within(await dialog().findByRole('region', { name: 'Saved now' }))
    expect(latest.getByText('Name: Water pumps')).toBeVisible()
    expect(dialog().getByRole('alert')).toBeVisible()
    expect(field(/Description/)).toHaveValue('All kinds')

    await send('Save')
    await isClosed()
    expect(versions).toEqual([1, 2])
  })

  it('sends only what was changed', async () => {
    const sent = answerPatch('/admin/regions/:id', () => saved())
    openSetup('/regions')
    await screen.findByText('North district')
    await press('Change North district')
    await userEvent.clear(field('Name'))
    await userEvent.type(field('Name'), 'North')
    await send('Save')
    await isClosed()
    expect(sent[0]!.body).toEqual({ expected_version: 1, name: 'North' })
  })

  it('switches off, and on again', async () => {
    const sent = answerPatch('/admin/skills/:id', () => saved())
    answerGet('/admin/skills', () =>
      page([skill(), skill({ id: 'k9', name: 'Old', active: false })]),
    )
    openSetup('/skills?show=all')
    await screen.findByText('Pumps')

    await press('Switch off Pumps')
    await send('Switch off')
    expect(await screen.findByText('Pumps is switched off.')).toBeVisible()
    await isClosed()
    await press('Switch on Old')
    await send('Switch on')
    expect(await screen.findByText('Old is switched on.')).toBeVisible()

    expect(sent.map(({ body }) => body.active)).toEqual([false, true])
  })

  it('an equipment type has skills that are required, good to have, or not needed', async () => {
    const sent = answerPut('/admin/asset-types/:id/skills', () => saved())
    openSetup('/asset-types')
    await screen.findByText('Needs Pumps')
    await press('Skills of Water pump')

    // One that is switched off cannot be added.
    await dialog().findByRole('button', { name: 'Pumps: required' })
    expect(dialog().queryByRole('button', { name: /Old skill/ })).not.toBeInTheDocument()
    await send('Pumps: required')
    await send('Electrical work: not needed')
    expect(dialog().getByRole('status')).toHaveTextContent('Electrical work: required')
    await send('Save')
    await isClosed()

    expect(sent[0]!.body).toEqual({
      expected_version: 4,
      skills: [
        { skill_id: 'k1', requirement: 'preferred' },
        { skill_id: 'k2', requirement: 'required' },
      ],
    })
  })

  it('does not overwrite skills that somebody else changed in the meantime', async () => {
    const sent = answerPut('/admin/asset-types/:id/skills', ({ body }) =>
      body.expected_version === 4 ? refusal(409, 'STALE_VERSION', { current_version: 5 }) : saved(),
    )
    openSetup('/asset-types')
    await screen.findByText('Needs Pumps')
    await press('Skills of Water pump')
    await dialog().findByRole('button', { name: 'Electrical work: not needed' })
    await send('Electrical work: not needed')

    answerGet('/admin/asset-types', () => page([assetType({ version: 5, skills: [] })]))
    await send('Save')

    expect(await dialog().findByRole('region', { name: 'Saved now' })).toBeVisible()
    expect(dialog().getByRole('button', { name: 'Electrical work: required' })).toBeVisible()
    await send('Save')
    await isClosed()
    expect(sent.map(({ body }) => body.expected_version)).toEqual([4, 5])
  })

  it('shows which equipment types need no skill', async () => {
    answerGet('/admin/asset-types', () => page([assetType({ skills: [] })]))
    openSetup('/asset-types')
    expect(await screen.findByText('No required skill')).toBeVisible()
  })
})
