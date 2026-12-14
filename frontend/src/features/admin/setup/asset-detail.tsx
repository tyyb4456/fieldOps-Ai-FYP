import { useState } from 'react'
import { Link } from 'react-router'
import { Day } from '@/components/date-time'
import { Facts, type Fact } from '@/components/facts'
import { Section } from '@/components/section'
import { StatusBadge } from '@/components/status-badge'
import { Button } from '@/components/ui/button'
import { ChangeAssetDialog, RetireAssetDialog } from './asset-dialogs'
import { setupPath } from './paths'
import { useMayEdit, type Asset } from './queries'
import { ASSET_STATUS } from './words'

export function AssetDetail({ asset }: { asset: Asset }) {
  const [open, setOpen] = useState<'change' | 'retire' | null>(null)
  const close = () => setOpen(null)
  const mayEdit = useMayEdit()
  const isRetired = asset.status === 'retired'
  const known: [label: string, value: string | null][] = [
    ['Reference', asset.external_ref],
    ['Type', asset.asset_type_name],
    ['Region', asset.service_region_name],
    ['Manufacturer', asset.manufacturer],
    ['Model', asset.model],
    ['Serial number', asset.serial_number],
    ['Address', asset.site_address],
    ['Where exactly', asset.location],
  ]
  const facts: Fact[] = [
    { label: 'Status', value: <StatusBadge {...ASSET_STATUS[asset.status]} /> },
    {
      label: 'Customer',
      value: (
        <Link className="underline" to={setupPath.customer(asset.customer_account_id)}>
          {asset.customer_name}
        </Link>
      ),
    },
    ...known.map(([label, value]) => ({ label, value: value ?? 'Not known' })),
    {
      label: 'Installed on',
      value: asset.install_date ? <Day on={asset.install_date} /> : 'Not known',
    },
    ...(asset.notes
      ? [{ label: 'Notes', value: <span className="whitespace-pre-wrap">{asset.notes}</span> }]
      : []),
  ]
  return (
    <div className="flex max-w-3xl flex-col gap-10">
      <Section
        title="About"
        action={
          mayEdit && (
            <Button
              variant="outline"
              aria-label="Change the equipment"
              onClick={() => setOpen('change')}
            >
              Change
            </Button>
          )
        }
      >
        <Facts facts={facts} />
      </Section>
      {mayEdit && (
        <Section title={isRetired ? 'Retired' : 'Retire'}>
          <div className="flex flex-col items-start gap-3">
            <p className="max-w-prose text-muted-foreground">
              {isRetired
                ? 'Nobody can report a new problem with it.'
                : 'For equipment that is gone or no longer serviced. Its history stays.'}
            </p>
            <Button
              variant={isRetired ? 'outline' : 'destructive'}
              onClick={() => setOpen('retire')}
            >
              {isRetired ? 'Bring back' : 'Retire equipment'}
            </Button>
          </div>
        </Section>
      )}
      {open === 'change' && <ChangeAssetDialog asset={asset} onClose={close} />}
      {open === 'retire' && <RetireAssetDialog asset={asset} onClose={close} />}
    </div>
  )
}
