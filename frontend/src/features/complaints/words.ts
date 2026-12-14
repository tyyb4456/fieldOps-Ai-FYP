import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'

export const SEVERITIES: Record<Schemas['Severity'], string> = {
  safety_risk: 'Safety risk',
  not_working: 'Not working',
  partly_working: 'Partly working',
  minor: 'Small problem',
}

/** Only for the staff. The backend never tells a customer. */
export const PRIORITIES: Record<Schemas['Priority'], StatusWords> = {
  urgent: { label: 'Urgent', tone: 'danger' },
  high: { label: 'High', tone: 'danger' },
  normal: { label: 'Normal', tone: 'neutral' },
  low: { label: 'Low', tone: 'ended' },
}

/** "CoolCo CC-200 · DEMO-AC-1 · Roof": what helps to tell two of the same type apart. */
export const assetFacts = (asset: Schemas['AssetDetails']) =>
  [
    [asset.manufacturer, asset.model].filter(Boolean).join(' '),
    asset.reference,
    asset.location,
    asset.site_address,
  ]
    .filter(Boolean)
    .join(' · ')

/** "error_code" as a person reads it. The names come from the form, the chat, or others. */
export const symptomName = (name: string) => {
  const words = name.replaceAll('_', ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export const symptomValue = (value: unknown) =>
  typeof value === 'boolean' ? (value ? 'Yes' : 'No') : String(value)
