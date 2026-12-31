import { useState } from 'react'
import { Facts } from '@/components/facts'
import { LoadMore } from '@/components/load-more'
import { Section } from '@/components/section'
import { LoadingState, QueryState } from '@/components/states'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { AddAssetDialog } from './asset-dialogs'
import { AssetList } from './asset-list'
import {
  AddContactDialog,
  ChangeCustomerDialog,
  SwitchContactDialog,
  SwitchCustomerDialog,
} from './customer-dialogs'
import {
  InvitationButtons,
  InvitationDialog,
  InvitationNote,
  type ChosenStep,
} from './invitation-access'
import { useAssets, useContacts, useMayEdit, type Contact, type Customer } from './queries'
import { INVITATIONS, inUse } from './words'

type Open = 'change' | 'switch' | 'contact' | 'asset' | Contact | null

export function CustomerDetail({ customer }: { customer: Customer }) {
  const [open, setOpen] = useState<Open>(null)
  const [chosen, setChosen] = useState<ChosenStep | null>(null)
  const close = () => setOpen(null)
  const mayEdit = useMayEdit()
  const contacts = useContacts(customer.id)
  const assets = useAssets({ customer_id: customer.id })
  const isOff = customer.status === 'inactive'

  return (
    <div className="flex flex-col gap-10">
      {isOff && (
        <div className="-mt-2">
          <StatusBadge {...inUse(false)} />
        </div>
      )}
      <Section
        title="About"
        action={
          mayEdit && (
            <Button
              variant="outline"
              aria-label="Change the customer"
              onClick={() => setOpen('change')}
            >
              Change
            </Button>
          )
        }
      >
        <Facts
          facts={[
            { label: 'Account reference', value: customer.account_ref ?? 'None' },
            { label: 'Email', value: customer.contact_email ?? 'None' },
            { label: 'Phone', value: customer.contact_phone ?? 'None' },
            {
              label: 'Address',
              value: <span className="whitespace-pre-wrap">{customer.address ?? 'None'}</span>,
            },
          ]}
        />
      </Section>

      <Section
        title="Contact people"
        action={
          mayEdit && (
            <Button variant="outline" onClick={() => setOpen('contact')}>
              Add contact person
            </Button>
          )
        }
      >
        <QueryState
          query={contacts}
          loading={<LoadingState rows={1} />}
          isEmpty={(items) => items.length === 0}
          empty={
            <p className="text-muted-foreground">
              Nobody yet. Without a contact person, nobody can report a problem for this customer.
            </p>
          }
        >
          {(items) => (
            <>
              <ul aria-label="Contact people" className="divide-y rounded-2xl border bg-card">
                {items.map((contact) => (
                  <li
                    key={contact.user_id}
                    className="flex flex-col justify-between gap-3 px-4 py-3 sm:flex-row sm:items-center"
                  >
                    <ContactFacts contact={contact} />
                    <div className="flex shrink-0 flex-wrap gap-2 empty:hidden">
                      {contact.invitation && (
                        <InvitationButtons invitation={contact.invitation} onChoose={setChosen} />
                      )}
                      {mayEdit && contact.can_change_status && (
                        <Button
                          variant="outline"
                          aria-label={`Switch ${contact.status === 'inactive' ? 'on' : 'off'} ${contact.name}`}
                          onClick={() => setOpen(contact)}
                        >
                          Switch {contact.status === 'inactive' ? 'on' : 'off'}
                        </Button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
              <LoadMore query={contacts} label="Show more people" />
            </>
          )}
        </QueryState>
      </Section>

      <Section
        title="Equipment"
        action={
          mayEdit && (
            <Button variant="outline" onClick={() => setOpen('asset')}>
              Add equipment
            </Button>
          )
        }
      >
        <QueryState
          query={assets}
          loading={<LoadingState rows={1} />}
          isEmpty={(items) => items.length === 0}
          empty={<p className="text-muted-foreground">There is no equipment yet.</p>}
        >
          {(items) => (
            <>
              <AssetList assets={items} withCustomer={false} />
              <LoadMore query={assets} label="Show more equipment" />
            </>
          )}
        </QueryState>
      </Section>

      {mayEdit && (
        <Section title={isOff ? 'Switched off' : 'Switch off'}>
          <div className="flex flex-col items-start gap-3">
            <p className="max-w-prose text-muted-foreground">
              {isOff
                ? 'Nobody can report a new problem for this customer.'
                : 'For a customer that you no longer work for. Open complaints go on, and everything stays.'}
            </p>
            <Button variant={isOff ? 'outline' : 'destructive'} onClick={() => setOpen('switch')}>
              {isOff ? 'Switch on again' : 'Switch off customer'}
            </Button>
          </div>
        </Section>
      )}

      {open === 'change' && <ChangeCustomerDialog customer={customer} onClose={close} />}
      {open === 'switch' && <SwitchCustomerDialog customer={customer} onClose={close} />}
      {open === 'contact' && <AddContactDialog customer={customer} onClose={close} />}
      {open === 'asset' && <AddAssetDialog customer={customer} onClose={close} />}
      {chosen && (
        <InvitationDialog
          chosen={chosen}
          latest={
            contacts.data?.find(({ user_id }) => user_id === chosen.invitation.user_id)
              ?.invitation ?? undefined
          }
          onClose={() => setChosen(null)}
        />
      )}
      {typeof open === 'object' && open && (
        <SwitchContactDialog
          customer={customer}
          // The latest state, also after a conflict.
          contact={contacts.data?.find(({ user_id }) => user_id === open.user_id) ?? open}
          onClose={close}
        />
      )}
    </div>
  )
}

function ContactFacts({ contact }: { contact: Contact }) {
  const { name, email, phone, status, invitation_status, invitation } = contact
  return (
    <div className="min-w-0">
      <p className="flex flex-wrap items-center gap-2 font-medium">
        <span className="wrap-anywhere">{name}</span>
        {status === 'inactive' && <StatusBadge {...inUse(false)} />}
      </p>
      <p className="text-sm wrap-anywhere text-muted-foreground">
        {[email, phone, status !== 'inactive' && INVITATIONS[invitation_status]]
          .filter(Boolean)
          .join(' · ')}
      </p>
      {invitation && (
        <p className="text-sm text-muted-foreground empty:hidden">
          <InvitationNote invitation={invitation} />
        </p>
      )}
    </div>
  )
}
