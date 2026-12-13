import { formatDate, formatDateTime } from '@/lib/format'

interface MomentProps {
  at: string
}

export const DateTime = ({ at }: MomentProps) => <time dateTime={at}>{formatDateTime(at)}</time>

export const DateOnly = ({ at }: MomentProps) => <time dateTime={at}>{formatDate(at)}</time>
