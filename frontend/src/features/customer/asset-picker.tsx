import { useState } from 'react'
import { useController, type Control } from 'react-hook-form'
import { Choice, ChoiceField } from '@/components/forms/field'
import { LoadMore } from '@/components/load-more'
import { SearchField } from '@/components/search-field'
import { QueryState } from '@/components/states'
import { assetFacts } from '@/features/complaints/words'
import { EquipmentPicture } from '@/features/equipment/picture'
import type { Schemas } from '@/lib/api/client'
import { useOwnAssets } from './queries'
import { NOT_LISTED, type Report } from './report'

type Asset = Schemas['AssetDetails']

interface AssetPickerProps {
  control: Control<Report>
  /** Chosen before the list was loaded, for a follow-up. */
  first: Asset | null
  onChange: (value: string) => void
}

export function AssetPicker({ control, first, onChange }: AssetPickerProps) {
  const [text, setText] = useState('')
  const [chosen, setChosen] = useState(first)
  const query = useOwnAssets(text)
  const { field, fieldState } = useController({ control, name: 'asset_id' })

  const choose = (value: string, asset: Asset | null) => {
    setChosen(asset)
    field.onChange(value)
    onChange(value)
  }
  const option = (value: string, title: string, detail: string, asset: Asset | null) => (
    <Choice
      key={value}
      name={field.name}
      value={value}
      title={title}
      detail={detail}
      picture={asset && <EquipmentPicture type={asset.type_name} />}
      checked={field.value === value}
      onChange={() => choose(value, asset)}
      onBlur={field.onBlur}
    />
  )

  return (
    <div className="flex flex-col gap-4">
      <SearchField label="Search your equipment" value={text} onChange={setText} />
      <ChoiceField label="Which equipment is it?" error={fieldState.error?.message}>
        {/* What was chosen stays on the screen, whatever the search finds. */}
        {chosen && option(chosen.id, chosen.type_name, assetFacts(chosen), chosen)}
        <QueryState
          query={query}
          isEmpty={(assets) => assets.length === 0}
          empty={
            <p className="py-2 text-muted-foreground">
              {text
                ? `Nothing was found for “${text}”.`
                : 'No equipment is registered for you yet.'}
            </p>
          }
        >
          {(assets) => (
            <>
              {assets
                .filter(({ id }) => id !== chosen?.id)
                .map((asset) => option(asset.id, asset.type_name, assetFacts(asset), asset))}
              <LoadMore query={query} label="Show more equipment" />
            </>
          )}
        </QueryState>
        <Choice
          // Always there, so an error can move the focus to this question.
          ref={field.ref}
          name={field.name}
          value={NOT_LISTED}
          title="My equipment is not on the list"
          detail="Describe it below: what it is, and where it stands."
          checked={field.value === NOT_LISTED}
          onChange={() => choose(NOT_LISTED, null)}
          onBlur={field.onBlur}
        />
      </ChoiceField>
    </div>
  )
}
