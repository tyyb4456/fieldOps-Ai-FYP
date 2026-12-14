import { changedSince, changes, filled } from './changes'

const before = { name: 'Pumps', description: 'All kinds' }

it('sends only what changed, and null for an emptied field', () => {
  expect(changes(before, { name: 'Pumps ', description: 'All kinds' })).toEqual({})
  expect(changes(before, { name: ' Water pumps ', description: ' ' })).toEqual({
    name: 'Water pumps',
    description: null,
  })
})

it('a new record has only the fields with something in them', () => {
  expect(filled({ name: ' Pumps ', description: ' ' })).toEqual({ name: 'Pumps' })
})

it('names what somebody else changed', () => {
  const labels = { name: 'Name', description: 'Description' }
  expect(changedSince(before, before, labels)).toEqual([])
  expect(changedSince(before, { name: 'Pumps', description: '' }, labels)).toEqual([
    { label: 'Description', value: 'empty' },
  ])
})
