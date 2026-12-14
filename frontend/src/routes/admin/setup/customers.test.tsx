import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Asset, Customer } from '@/features/admin/setup/queries'
import {
  assetType,
  contact,
  customer,
  openSetup,
  ownedAsset,
  saved,
  someSetup,
} from '@/test/admin-setup'
import { heading } from '@/test/customer'
import { choose, dialog, field, fill, isClosed, press, send } from '@/test/dialog'
import { answerGet, answerPatch, answerPost, page, refusal } from '@/test/server'

vi.mock('@clerk/react', () => import('@/test/clerk'))

/** What the server has now. A test changes it like another person would. */
let current: Customer
let asset: Asset

beforeEach(() => {
  someSetup()
  current = customer()
  asset = ownedAsset()
  answerGet('/admin/customers/:id', () => Response.json(current))
  answerGet('/admin/assets/:id', () => Response.json(asset))
})

async function showCustomer() {
  openSetup('/customers/c1')
  await heading(current.name)
}

async function showAsset() {
  openSetup('/assets/e1')
  await heading('Water pump · PUMP-1')
}

describe('customers', () => {
  it('shows what is missing, and the link of an issue filters', async () => {
    const requests = answerGet('/admin/customers', () =>
      page([customer({ contact_count: 0, asset_count: 0 })]),
    )
    openSetup('/customers?missing=no_contacts')
    const list = within(await screen.findByRole('list', { name: 'Customers' }))
    expect(list.getByRole('link', { name: 'Green Hotel' })).toHaveAttribute(
      'href',
      '/admin/setup/customers/c1',
    )
    expect(list.getByText('No contact person')).toBeVisible()
    expect(list.getByText('No equipment')).toBeVisible()
    expect(Object.fromEntries(new URL(requests[0]!.url).searchParams)).toEqual({
      status: 'active',
      missing: 'no_contacts',
    })
  })

  it('says when there are none, and when it could not be loaded', async () => {
    answerGet('/admin/customers', () => page([]))
    const { unmount } = openSetup('/customers')
    expect(await screen.findByText('There are no customers yet')).toBeVisible()
    unmount()
    answerGet('/admin/customers', () => refusal(403, 'FORBIDDEN'))
    openSetup('/customers')
    expect(await screen.findByRole('alert')).toBeVisible()
  })

  it('adds one and opens it', async () => {
    let taken = true
    const sent = answerPost('/admin/customers', () => {
      if (!taken) return saved({ id: 'c1', change: 'created' })
      return refusal(409, 'CODE_IN_USE', {
        fields: [{ field: 'account_ref', problem: 'It is in use.' }],
      })
    })
    openSetup('/customers')
    await screen.findByRole('link', { name: 'Green Hotel' })
    await press('Add customer')
    await send('Add')
    expect(await dialog().findByText('Write a reference.')).toBeVisible()
    await fill('Name', 'Green Hotel')
    await fill('Account reference', 'C-1')
    await fill(/Address/, 'Main Street 1')
    await send('Add')
    expect(await dialog().findByText(/in use/)).toBeVisible()
    taken = false
    await send('Add')
    await heading('Green Hotel')
    expect(sent.at(-1)!.body).toEqual({
      name: 'Green Hotel',
      account_ref: 'C-1',
      address: 'Main Street 1',
    })
  })

  it('changes it, and shows what somebody else changed', async () => {
    const sent = answerPatch('/admin/customers/:id', ({ body }) =>
      body.expected_version === 5 ? refusal(409, 'STALE_VERSION', { current_version: 6 }) : saved(),
    )
    await showCustomer()
    await press('Change the customer')
    await fill(/Address/, '')
    current = customer({ contact_phone: '555', version: 6 })
    await send('Save')
    const latest = within(await dialog().findByRole('region', { name: 'Saved now' }))
    expect(await latest.findByText('Phone: 555')).toBeVisible()
    expect(field(/Address/)).toHaveValue('')
    await send('Save')
    await isClosed()
    expect(sent.at(-1)!.body).toEqual({ expected_version: 6, address: null })
  })

  it('switches off with a reason', async () => {
    const sent = answerPatch('/admin/customers/:id', () => {
      current = customer({ status: 'inactive', version: 6 })
      return saved()
    })
    await showCustomer()
    await press('Switch off customer')
    await send('Switch off')
    expect(await screen.findByText('Green Hotel is switched off.')).toBeVisible()
    expect(sent[0]!.body).toEqual({ expected_version: 5, status: 'inactive', reason: null })
    expect(await screen.findByRole('button', { name: 'Switch on again' })).toBeVisible()
  })

  it('adds a contact person', async () => {
    answerGet('/admin/customers/:id/contacts', () => page([]))
    const sent = answerPost('/admin/customers/:id/contacts', () => saved({ change: 'created' }))
    await showCustomer()
    expect(await screen.findByText(/Nobody yet/)).toBeVisible()
    await press('Add contact person')
    await send('Add')
    expect(await dialog().findByText('Write an email address.')).toBeVisible()
    await fill('Name', 'George Hill')
    await fill('Email', 'george@example.test')
    await send('Add')
    await isClosed()
    expect(sent[0]!.body).toEqual({ name: 'George Hill', email: 'george@example.test' })
  })

  it('switches a contact off only with a reason, and only if the backend allows it', async () => {
    answerGet('/admin/customers/:id/contacts', () =>
      page([contact(), contact({ user_id: 'p2', name: 'Maya Lind', can_change_status: false })]),
    )
    const sent = answerPatch('/admin/customers/:id/contacts/:user', () => saved())
    await showCustomer()
    await screen.findByText('Maya Lind')
    expect(screen.queryByRole('button', { name: /Maya Lind/ })).not.toBeInTheDocument()
    await press('Switch off Farah Malik')
    await send('Switch off')
    expect(await dialog().findByText('Say why.')).toBeVisible()
    await fill(/Why/, 'Left the hotel')
    await send('Switch off')
    await isClosed()
    expect(sent[0]!.body).toEqual({
      expected_version: 1,
      status: 'inactive',
      reason: 'Left the hotel',
    })
  })

  it('a contact that was changed in the meantime keeps the reason in the form', async () => {
    const sent = answerPatch('/admin/customers/:id/contacts/:user', ({ body }) => {
      answerGet('/admin/customers/:id/contacts', () => page([contact({ version: 2 })]))
      return body.expected_version === 1
        ? refusal(409, 'STALE_VERSION', { current_version: 2 })
        : saved()
    })
    await showCustomer()
    await screen.findByText('Farah Malik')
    await press('Switch off Farah Malik')
    await fill(/Why/, 'Left the hotel')
    await send('Switch off')
    expect(await dialog().findByRole('alert')).toBeVisible()
    expect(field(/Why/)).toHaveValue('Left the hotel')
    await waitFor(() => expect(dialog().getByRole('button', { name: 'Switch off' })).toBeEnabled())
    await send('Switch off')
    await isClosed()
    expect(sent.map(({ body }) => body.expected_version)).toEqual([1, 2])
  })

  it('adds equipment, and says when the serial number is there twice', async () => {
    const sent = answerPost('/admin/assets', () =>
      saved({ change: 'created', warnings: ['duplicate_serial_number'] }),
    )
    await showCustomer()
    await screen.findByRole('link', { name: 'Water pump · PUMP-1' })
    await press('Add equipment')
    await dialog().findByLabelText('Type')
    await send('Add')
    expect(await dialog().findByText('Choose a type.')).toBeVisible()
    await choose('Type', 'Water pump')
    await fill(/Serial number/, 'S-1')
    await send('Add')
    await isClosed()
    expect(sent[0]!.body).toEqual({
      customer_account_id: 'c1',
      asset_type_id: 'y1',
      serial_number: 'S-1',
    })
    expect(await screen.findByText(/same manufacturer and serial number/)).toBeVisible()
    await heading('Green Hotel')
  })
})

describe('equipment', () => {
  it('filters by customer, type, region and status', async () => {
    const requests = answerGet('/admin/assets', () => page([]))
    openSetup('/assets')
    expect(await screen.findByText('There is no equipment yet')).toBeVisible()

    await press('Customer: All')
    await userEvent.click(await dialog().findByRole('radio', { name: /Green Hotel/ }))
    await send('Show')
    await screen.findByRole('button', { name: 'Customer: Green Hotel' })
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'Water pump')
    await userEvent.selectOptions(screen.getByLabelText('Region'), 'North district')
    await userEvent.selectOptions(screen.getByLabelText('Show'), 'Retired')
    await waitFor(() =>
      expect(Object.fromEntries(new URL(requests.at(-1)!.url).searchParams)).toEqual({
        status: 'retired',
        customer_id: 'c1',
        asset_type_id: 'y1',
        region_id: 'g1',
      }),
    )

    await press('Show all customers')
    await waitFor(() =>
      expect(new URL(requests.at(-1)!.url).searchParams.has('customer_id')).toBe(false),
    )
  })

  it('adds one for a customer that was searched, and opens it', async () => {
    const searched = answerGet('/admin/customers', () => page([customer()]))
    const sent = answerPost('/admin/assets', () => saved({ id: 'e1', change: 'created' }))
    openSetup('/assets')
    await screen.findByRole('link', { name: /PUMP-1/ })
    await press('Add equipment')
    await dialog().findByLabelText('Type')
    await send('Add')
    expect(await dialog().findByText('Choose a customer.')).toBeVisible()

    await userEvent.type(dialog().getByRole('searchbox'), 'green')
    await waitFor(() => expect(new URL(searched.at(-1)!.url).searchParams.get('q')).toBe('green'))
    await userEvent.click(await dialog().findByRole('radio', { name: /Green Hotel/ }))
    await waitFor(() => expect(dialog().queryByText('Choose a customer.')).not.toBeInTheDocument())
    await choose('Type', 'Water pump')
    await fill(/Installed on/, '2025-05-01')
    await send('Add')
    await heading('Water pump · PUMP-1')
    expect(sent[0]!.body).toEqual({
      customer_account_id: 'c1',
      asset_type_id: 'y1',
      install_date: '2025-05-01',
    })
  })

  it('changes it, keeps a type that was switched off, and names what changed', async () => {
    answerGet('/admin/asset-types', () => page([assetType({ active: false })]))
    const sent = answerPatch('/admin/assets/:id', ({ body }) =>
      body.expected_version === 6 ? refusal(409, 'STALE_VERSION', { current_version: 7 }) : saved(),
    )
    await showAsset()
    expect(screen.getByText('1 Mar 2024')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Green Hotel' })).toHaveAttribute(
      'href',
      '/admin/setup/customers/c1',
    )
    await press('Change the equipment')
    expect(await dialog().findByLabelText('Type')).toHaveDisplayValue('Water pump')
    await choose('Region', 'No region')

    asset = ownedAsset({ version: 7, asset_type_id: 'y2', asset_type_name: 'Generator' })
    await send('Save')
    const latest = within(await dialog().findByRole('region', { name: 'Saved now' }))
    expect(await latest.findByText('Type: Generator')).toBeVisible()
    await send('Save')
    await isClosed()
    expect(sent.at(-1)!.body).toEqual({ expected_version: 7, service_region_id: null })
  })

  it('retires it and brings it back', async () => {
    const sent = answerPatch('/admin/assets/:id', ({ body }) => {
      asset = ownedAsset({ status: body.status as Asset['status'], version: asset.version + 1 })
      return saved()
    })
    await showAsset()
    await press('Retire equipment')
    await fill(/Why/, 'Replaced')
    await send('Retire')
    expect(await screen.findByText('Water pump · PUMP-1 is retired.')).toBeVisible()
    await userEvent.click(await screen.findByRole('button', { name: 'Bring back' }))
    await send('Bring back')
    expect(await screen.findByText('Water pump · PUMP-1 is in use again.')).toBeVisible()
    expect(sent.map(({ body }) => body)).toEqual([
      { expected_version: 6, status: 'retired', reason: 'Replaced' },
      { expected_version: 7, status: 'active', reason: null },
    ])
  })
})
