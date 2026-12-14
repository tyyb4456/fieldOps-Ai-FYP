import { useMutation, useQuery } from '@tanstack/react-query'
import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import { ApiError } from '@/lib/api/errors'
import { BACKGROUND_INTERVAL } from '@/lib/query/intervals'
import { useAction } from '@/lib/query/use-action'
import { usePages } from '@/lib/query/use-pages'

export type Import = Schemas['ImportOut']
export type ImportRow = Schemas['ImportRowOut']
export type ImportType = Schemas['ImportType']
export type RowAction = Schemas['RowAction']

const key = (...parts: unknown[]) => ['setup', 'imports', ...parts]
const header = (idempotencyKey: string) => ({ 'Idempotency-Key': idempotencyKey })

/** A worker has something to do, so the screen looks again by itself. */
export const isWorking = ({ status }: Import) =>
  status === 'uploaded' || status === 'validating' || status === 'committing'

export function useImports() {
  const api = useApi()
  return usePages<Import>(
    key('list'),
    (cursor, signal) =>
      send(api.GET('/api/v1/admin/imports', { params: { query: { cursor, limit: 10 } }, signal })),
    { refreshAfter: (imports) => imports.some(isWorking) && BACKGROUND_INTERVAL },
  )
}

export function useImport(id: string) {
  const api = useApi()
  return useQuery<Import, ApiError>({
    queryKey: key('one', id),
    refetchInterval: ({ state }) =>
      Boolean(state.data && isWorking(state.data)) && BACKGROUND_INTERVAL,
    queryFn: ({ signal }) =>
      send(
        api.GET('/api/v1/admin/imports/{import_id}', {
          params: { path: { import_id: id } },
          signal,
        }),
      ),
  })
}

/** The status is part of the key, because the rows change with it. */
export function useImportRows({ id, status }: Import, action: RowAction | undefined) {
  const api = useApi()
  return usePages<ImportRow>(key('rows', id, status, action), (cursor, signal) =>
    send(
      api.GET('/api/v1/admin/imports/{import_id}/rows', {
        params: { path: { import_id: id }, query: { action, cursor } },
        signal,
      }),
    ),
  )
}

/** A file that was saved again after it was chosen cannot be read by the browser any more. */
async function readNow(file: File) {
  try {
    return new File([await file.arrayBuffer()], file.name, { type: file.type })
  } catch {
    throw new ApiError(
      422,
      'FILE_NOT_READABLE',
      'This file was changed or moved after you chose it. Choose it again.',
    )
  }
}

export function useUpload() {
  const api = useApi()
  return useAction(async (input: { type: ImportType; file: File }, idempotencyKey) => {
    const form = new FormData()
    form.set('type', input.type)
    form.set('file', await readNow(input.file))
    return send(
      api.POST('/api/v1/admin/imports', {
        params: { header: header(idempotencyKey) },
        // The generated type of a file is text.
        body: { type: input.type, file: input.file.name },
        bodySerializer: () => form,
      }),
    )
  })
}

export function useCommitImport(id: string) {
  const api = useApi()
  return useAction((body: Schemas['ImportCommit'], idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/imports/{import_id}/commit', {
        params: { path: { import_id: id }, header: header(idempotencyKey) },
        body,
      }),
    ),
  )
}

export function useCancelImport(id: string) {
  const api = useApi()
  return useAction((_: void, idempotencyKey) =>
    send(
      api.POST('/api/v1/admin/imports/{import_id}/cancel', {
        params: { path: { import_id: id }, header: header(idempotencyKey) },
      }),
    ),
  )
}

// --- Files ----------------------------------------------------------------------------------

/** A plain link cannot carry the sign-in, so the file is loaded first and then saved. */
function saveFile(content: Blob, name: string) {
  const address = URL.createObjectURL(content)
  const link = document.createElement('a')
  link.href = address
  link.download = name
  link.click()
  // Some browsers read it a little later.
  setTimeout(() => URL.revokeObjectURL(address), 10_000)
}

const useDownload = (load: () => Promise<unknown>, name: string) =>
  useMutation<void, ApiError, void>({
    mutationFn: async () => saveFile((await load()) as Blob, name),
  })

export function useTemplate(type: ImportType) {
  const api = useApi()
  const load = () =>
    send(
      api.GET('/api/v1/admin/imports/templates/{import_type}', {
        params: { path: { import_type: type } },
        parseAs: 'blob',
      }),
    )
  return useDownload(load, `${type}.csv`)
}

export function useErrorsFile({ id, type }: Import) {
  const api = useApi()
  const load = () =>
    send(
      api.GET('/api/v1/admin/imports/{import_id}/errors.csv', {
        params: { path: { import_id: id } },
        parseAs: 'blob',
      }),
    )
  return useDownload(load, `${type}-errors.csv`)
}
