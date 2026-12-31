import { kindOf } from './kind'

it.each([
  ['Air conditioning unit', 'cooling'],
  ['AC', 'cooling'],
  ['Split unit', 'cooling'],
  ['Water pump', 'pump'],
  ['Backup generator', 'generator'],
  ['Walk-in freezer', 'cold'],
  ['Cold room cooling unit', 'cold'],
  // Words inside of other words.
  ['Vacuum machine', 'other'],
  ['Pumpkin cutter', 'other'],
  ['Lift', 'other'],
  ['', 'other'],
  [null, 'other'],
] as const)('%s is drawn as %s', (type, kind) => {
  expect(kindOf(type)).toBe(kind)
})
