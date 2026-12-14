/** CSV imports in words for an admin. */

import type { StatusWords } from '@/components/status-badge'
import type { Schemas } from '@/lib/api/client'
import type { Import, ImportType, RowAction } from './import-queries'
import { setupPath } from './paths'

type Counts = Schemas['SetupCountsOut']

interface TypeWords {
  type: ImportType
  label: string
  path: string
  /** Records that the rows name, so they have to be there first. */
  needs: ImportType[]
  hints: string[]
}

/** In the order in which they are loaded. */
export const IMPORT_TYPES: readonly TypeWords[] = [
  {
    type: 'skills',
    label: 'Skills',
    path: setupPath.skills,
    needs: [],
    hints: ['Each skill has a short code, such as HVAC. Technicians and equipment types use it.'],
  },
  {
    type: 'regions',
    label: 'Regions',
    path: setupPath.regions,
    needs: [],
    hints: ['Leave this out if your technicians work everywhere.'],
  },
  {
    type: 'asset_types',
    label: 'Equipment types',
    path: setupPath.assetTypes,
    needs: ['skills'],
    hints: [
      'Put several skill codes into one cell with a semicolon: HVAC;ELEC.',
      'A technician must have the required skills. The preferred ones are good to have.',
    ],
  },
  {
    type: 'technicians',
    label: 'Technicians',
    path: setupPath.technicians,
    needs: ['skills'],
    hints: [
      'Skills have a level, and a last day if you like: HVAC:expert;ELEC:qualified:2027-06-30.',
      'Work days look like MON;TUE;WED. The same hours count for each of them. Set breaks and different hours on the page of the technician.',
    ],
  },
  {
    type: 'customers',
    label: 'Customers',
    path: setupPath.customers,
    needs: [],
    hints: ['Your own customer number finds the customer again. It must not change later.'],
  },
  {
    type: 'contacts',
    label: 'Contact people',
    path: setupPath.customers,
    needs: ['customers'],
    hints: ['A person who looks after several customers gets one row for each of them.'],
  },
  {
    type: 'assets',
    label: 'Equipment',
    path: setupPath.assets,
    needs: ['asset_types', 'customers'],
    hints: ['Write dates like 2024-05-31. Excel may change them when it opens the file.'],
  },
]

export const importType = (type: ImportType) => IMPORT_TYPES.find((one) => one.type === type)!

/** What comes after this one. */
export const nextType = (type: ImportType) =>
  IMPORT_TYPES[IMPORT_TYPES.findIndex((one) => one.type === type) + 1]

/** "skills" and "equipment types", if there are none yet. */
export const missingFirst = (type: ImportType, counts: Counts | undefined) =>
  importType(type)
    .needs.filter((needed) => counts?.[needed] === 0)
    .map((needed) => importType(needed).label.toLowerCase())

export const IMPORT_STATUS: Record<Schemas['ImportStatus'], StatusWords> = {
  uploaded: { label: 'Waiting for the check', tone: 'neutral' },
  validating: { label: 'Being checked', tone: 'neutral' },
  validated: { label: 'Checked, not applied yet', tone: 'attention' },
  committing: { label: 'Being applied', tone: 'neutral' },
  completed: { label: 'Applied', tone: 'success' },
  completed_with_errors: { label: 'Applied, some rows left out', tone: 'neutral' },
  failed: { label: 'Failed', tone: 'danger' },
  cancelled: { label: 'Cancelled', tone: 'ended' },
  expired: { label: 'Not applied in time', tone: 'ended' },
}

export const IMPORT_PROBLEMS: Record<Schemas['ImportProblem'], string> = {
  not_an_admin:
    'The person who applied it is no longer an admin of this organization. Another admin can upload the file again.',
  file_missing: 'The uploaded file is gone. Upload it again.',
  gave_up: 'It was started several times and never finished. Upload the file again.',
  unexpected: 'This is a problem on our side. Upload the file again.',
}

export const ROW_ACTIONS: Record<RowAction, StatusWords> = {
  create: { label: 'New', tone: 'neutral' },
  update: { label: 'Changed', tone: 'neutral' },
  unchanged: { label: 'Already like this', tone: 'ended' },
  error: { label: 'Error', tone: 'danger' },
}

export const ROW_FILTERS = [
  ['', 'All rows'],
  ...(['error', 'create', 'update', 'unchanged'] as const).map(
    (action) => [action, action === 'error' ? 'With errors' : ROW_ACTIONS[action].label] as const,
  ),
] as const

const NUMBER = new Intl.NumberFormat('en-GB')
/** 5,000 */
export const formatCount = (count: number) => NUMBER.format(count)

export const rowsOf = (count: number) => `${formatCount(count)} ${count === 1 ? 'row' : 'rows'}`

/** What an apply would change. */
export const changesOf = ({ counts }: Import) => counts.create + counts.update
