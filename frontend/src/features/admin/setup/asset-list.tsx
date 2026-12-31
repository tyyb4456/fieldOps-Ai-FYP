import { RecordList, type Column } from '@/components/record-list'
import { StatusBadge } from '@/components/status-badge'
import { EquipmentPicture } from '@/features/equipment/picture'
import { setupPath } from './paths'
import type { Asset } from './queries'
import { ASSET_STATUS, assetName } from './words'

const product = ({ manufacturer, model, serial_number }: Asset) =>
  [manufacturer, model, serial_number].filter(Boolean).join(' · ')

const PRODUCT: Column<Asset> = { title: 'Product', cell: product }
const CUSTOMER: Column<Asset> = { title: 'Customer', cell: ({ customer_name }) => customer_name }
const REST: Column<Asset>[] = [
  { title: 'Region', cell: ({ service_region_name }) => service_region_name ?? 'None' },
  { title: 'Status', cell: ({ status }) => <StatusBadge {...ASSET_STATUS[status]} /> },
]

interface AssetListProps {
  assets: Asset[]
  /** On the page of one customer, it would say the same in every row. */
  withCustomer?: boolean
}

export function AssetList({ assets, withCustomer = true }: AssetListProps) {
  return (
    <RecordList
      label="Equipment"
      items={assets}
      keyOf={({ id }) => id}
      link={(asset) => ({ to: setupPath.asset(asset.id), text: assetName(asset) })}
      linkTitle="Equipment"
      picture={({ asset_type_name }) => <EquipmentPicture type={asset_type_name} />}
      columns={withCustomer ? [CUSTOMER, PRODUCT, ...REST] : [PRODUCT, ...REST]}
      card={(asset) => (
        <div className="mt-1 text-sm text-muted-foreground">
          <p className="wrap-anywhere empty:hidden">{product(asset)}</p>
          <p className="wrap-anywhere empty:hidden">
            {[withCustomer && asset.customer_name, asset.service_region_name]
              .filter(Boolean)
              .join(' · ')}
          </p>
          {asset.status === 'retired' && (
            <div className="mt-2">
              <StatusBadge {...ASSET_STATUS.retired} />
            </div>
          )}
        </div>
      )}
    />
  )
}
