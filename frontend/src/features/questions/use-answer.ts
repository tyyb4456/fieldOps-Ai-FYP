import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import { useAction } from '@/lib/query/use-action'
import type { Target } from '@/features/files/queries'

export type Question = Schemas['InformationRequestDetails']

interface Answered {
  questionId: string
  answers: Schemas['AnswerSubmission']['answers']
  evidence_ids?: string[]
}

export function useAnswer() {
  const api = useApi()
  return useAction(({ questionId, answers, evidence_ids = [] }: Answered, key) =>
    send(
      api.POST('/api/v1/information-requests/{request_id}/responses', {
        params: { path: { request_id: questionId }, header: { 'Idempotency-Key': key } },
        body: { answers, evidence_ids },
      }),
    ),
  )
}

/** Where the photos and files of an answer go: the complaint, or the technician's job. */
export function answerTarget(question: Question): Target | null {
  if (question.kind === 'complaint_clarification') return { complaintId: question.complaint_id }
  return question.work_order_id ? { workOrderId: question.work_order_id } : null
}
