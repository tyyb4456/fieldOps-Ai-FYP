import { useParams } from 'react-router'
import { Page } from '@/components/layout/page'
import { QueryState } from '@/components/states'
import { AssetDetail } from '@/features/admin/setup/asset-detail'
import { setupPath } from '@/features/admin/setup/paths'
import { useAsset } from '@/features/admin/setup/queries'
import { assetName } from '@/features/admin/setup/words'

export function Asset() {
  const { assetId = '' } = useParams()
  const query = useAsset(assetId)
  return (
    <Page
      title={query.data ? assetName(query.data) : 'Equipment'}
      back={{ to: setupPath.assets, label: 'Equipment' }}
    >
      <QueryState query={query}>
        {(asset) => <AssetDetail key={asset.id} asset={asset} />}
      </QueryState>
    </Page>
  )
}
