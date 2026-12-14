import type { CatalogKind } from './queries'

interface CatalogWords {
  title: string
  /** "Add a skill", "Change the skill". */
  one: string
  about: string
  empty: string
  codeHint: string
  off: string
}

const CODE = '2 to 40 letters, digits, “_” or “-”. It cannot be changed later.'

export const CATALOGS: Record<CatalogKind, CatalogWords> = {
  skills: {
    title: 'Skills',
    one: 'skill',
    about: 'What your technicians can do. Equipment types ask for them, and technicians have them.',
    empty: 'Add what your jobs need, for example “Electrical work”.',
    codeHint: `For example ELECTRICAL. ${CODE}`,
    off: 'Nobody can choose it any more. Where it is used already, it stays.',
  },
  regions: {
    title: 'Regions',
    one: 'region',
    about: 'Where you work. You can leave them out if everybody works everywhere.',
    empty: 'You only need them if technicians work in different areas.',
    codeHint: `For example NORTH. ${CODE}`,
    off: 'Nobody can choose it any more. Where it is used already, it stays.',
  },
  'asset-types': {
    title: 'Equipment types',
    one: 'equipment type',
    about: 'What you service, and which skills a job on it needs.',
    empty: 'Add what you service, for example “Water pump”.',
    codeHint: `For example WATER_PUMP. ${CODE}`,
    off: 'Nobody can choose it for new equipment. Equipment that has this type keeps it.',
  },
}
