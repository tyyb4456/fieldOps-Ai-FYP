import type { UseMutationResult } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { FormError } from '@/components/forms/form-error'
import { Button } from '@/components/ui/button'
import { messageOf, type ApiError } from '@/lib/api/errors'

interface DownloadButtonProps {
  label: string
  download: UseMutationResult<void, ApiError, void>
}

export function DownloadButton({ label, download }: DownloadButtonProps) {
  const { mutate, isPending, error } = download
  return (
    <div className="flex flex-col items-start gap-2">
      <Button type="button" variant="outline" disabled={isPending} onClick={() => mutate()}>
        <Download aria-hidden />
        {isPending ? 'Loading…' : label}
      </Button>
      <FormError>{error && messageOf(error)}</FormError>
    </div>
  )
}
