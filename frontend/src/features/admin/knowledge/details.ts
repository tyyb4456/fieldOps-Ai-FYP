import { z } from 'zod'
import { optionalText, requiredText } from '@/components/forms/use-action-form'
import type { Document } from './queries'

/** What both forms about a document have in common. */

export const detailsSchema = z.object({
  title: requiredText(200, 'Give the document a title.'),
  doc_type: z.enum(['manual', 'parts']),
  publisher: optionalText(200),
  revision: optionalText(50),
  language: z.string(),
  audience: z.enum(['technical', 'customer']),
  equipment: z.array(
    z.object({
      manufacturer: requiredText(120, 'Name the manufacturer.'),
      model: requiredText(120, 'Name the model.'),
    }),
  ),
})
export type DetailsValues = z.infer<typeof detailsSchema>

export const valuesOf = (document?: Document): DetailsValues => ({
  title: document?.title ?? '',
  doc_type: document?.doc_type ?? 'manual',
  publisher: document?.publisher ?? '',
  revision: '',
  language: document?.language ?? 'en',
  audience: document?.audience ?? 'technical',
  equipment: document?.equipment ?? [],
})

/** As it is sent. The revision belongs to the file and not to the document. */
export const detailsOf = (values: DetailsValues) => ({
  title: values.title.trim(),
  doc_type: values.doc_type,
  publisher: values.publisher.trim() || null,
  language: values.language,
  audience: values.audience,
  equipment: values.equipment.map(({ manufacturer, model }) => ({
    manufacturer: manufacturer.trim(),
    model: model.trim(),
  })),
})
