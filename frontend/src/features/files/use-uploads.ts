import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, messageOf } from '@/lib/api/errors'
import { useUploadFile, type SavedFile, type Target } from './queries'
import { checkFile, MAX_FILES } from './words'

export type ChosenStatus = 'waiting' | 'sending' | 'sent' | 'failed' | 'refused'

/** A file that the person chose, and what happened to it. */
export interface Chosen {
  /** Only for this screen. */
  id: string
  file: File
  status: ChosenStatus
  /** From 0 to 1, while it is sent. */
  progress: number
  error: string | null
  /** Trying again can help: the connection or the server failed, not the file. */
  retry: boolean
  saved: SavedFile | null
}

interface UploadsOptions {
  /** Null until it is known: a new complaint is saved before its photos. */
  target: Target | null
  /** For a form that is sent later and names the files. */
  draft: boolean
}

let counter = 0

/**
 * Photos and files that go one after the other, so a weak connection carries one at a time.
 * A failed one waits until the person tries it again, or removes it. The same file keeps its
 * key, so it is never saved twice.
 */
export function useUploads({ target, draft }: UploadsOptions) {
  const upload = useUploadFile()
  const [chosen, setChosen] = useState<Chosen[]>([])
  const current = useRef<Chosen[]>([])
  const targetRef = useRef(target)
  const running = useRef(false)

  const change = useCallback((id: string, values: Partial<Chosen>) => {
    current.current = current.current.map((one) => (one.id === id ? { ...one, ...values } : one))
    setChosen(current.current)
  }, [])

  const run = useCallback(async () => {
    if (running.current || !targetRef.current) return
    running.current = true
    try {
      let next: Chosen | undefined
      while ((next = current.current.find(({ status }) => status === 'waiting'))) {
        const { id, file } = next
        change(id, { status: 'sending', progress: 0, error: null, retry: false })
        try {
          const saved = await upload.mutateAsync({
            target: targetRef.current as Target,
            file,
            draft,
            onProgress: (progress) => change(id, { progress }),
          })
          change(id, { status: 'sent', progress: 1, saved })
        } catch (error) {
          const known = error instanceof ApiError
          change(id, {
            status: 'failed',
            error: known ? messageOf(error) : 'This file was not sent.',
            retry: !known || error.isTemporary || error.code === 'RATE_LIMITED',
          })
        }
      }
    } finally {
      running.current = false
    }
  }, [change, draft, upload])

  useEffect(() => {
    targetRef.current = target
    if (target) void run()
  }, [target, run])

  /** Checks each file at once, and sends it when the place for it is known. */
  const choose = (files: Iterable<File>) => {
    const room = MAX_FILES - current.current.filter(({ status }) => status !== 'refused').length
    const added = [...files].map((file, index): Chosen => {
      const problem =
        index >= room ? `At most ${MAX_FILES} photos and files can be added.` : checkFile(file)
      return {
        id: `chosen-${++counter}`,
        file,
        status: problem ? 'refused' : 'waiting',
        progress: 0,
        error: problem,
        retry: false,
        saved: null,
      }
    })
    current.current = [...current.current, ...added]
    setChosen(current.current)
    void run()
  }

  const remove = (id: string) => {
    current.current = current.current.filter((one) => one.id !== id || one.status === 'sending')
    setChosen(current.current)
  }

  const retry = (id: string) => {
    change(id, { status: 'waiting', error: null, progress: 0 })
    void run()
  }

  const usable = chosen.filter(({ status }) => status !== 'refused')
  return {
    chosen,
    choose,
    remove,
    retry,
    /** Of the saved ones, for `evidence_ids`. */
    ids: usable.flatMap(({ saved }) => (saved ? [saved.id] : [])),
    /** Something is still on its way. */
    busy: usable.some(({ status }) => status === 'waiting' || status === 'sending'),
    failed: chosen.filter(({ status }) => status === 'failed' || status === 'refused').length,
    sent: usable.filter(({ status }) => status === 'sent').length,
    total: usable.length,
  }
}

export type Uploads = ReturnType<typeof useUploads>

/** Why a form with files cannot be sent yet. Nothing is left out without the person knowing. */
export function waitFor({ busy, failed }: Uploads): string | null {
  if (busy) return 'Wait until your photos and files are sent.'
  if (failed) return 'Some photos or files were not sent. Try them again, or remove them.'
  return null
}
