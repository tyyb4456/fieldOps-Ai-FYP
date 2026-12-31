/** The equipment that has a drawing of its own. */
export type Kind = 'cooling' | 'cold' | 'pump' | 'generator' | 'other'

/**
 * Each organization names its types itself, so this only looks for words. The first match counts:
 * "Cold room cooling unit" is a cold room.
 */
const WORDS: [Kind, RegExp][] = [
  ['cold', /\b(fridges?|refrigerators?|freezers?|cold (room|store|storage)s?|chillers?)\b/i],
  ['cooling', /\b(ac|a\/c|hvac|air[- ]?con\w*|split units?|cooling)\b/i],
  ['pump', /\bpumps?\b/i],
  ['generator', /\b(generators?|gensets?)\b/i],
]

/** What to draw for the name of a type. Without a match: a machine that could be anything. */
export const kindOf = (type: string | null | undefined): Kind =>
  WORDS.find(([, words]) => type && words.test(type))?.[0] ?? 'other'
