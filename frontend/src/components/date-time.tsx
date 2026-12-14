import { formatDate, formatDateTime, formatDay } from '@/lib/format'

interface MomentProps {
  at: string
}

export const DateTime = ({ at }: MomentProps) => <time dateTime={at}>{formatDateTime(at)}</time>

export const DateOnly = ({ at }: MomentProps) => <time dateTime={at}>{formatDate(at)}</time>

/** A date without a time, such as the last day of a certificate. */
export const Day = ({ on }: { on: string }) => <time dateTime={on}>{formatDay(on)}</time>
