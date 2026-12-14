import { useApi } from '@/lib/api/api-context'
import { send, type Schemas } from '@/lib/api/client'
import { useAction } from '@/lib/query/use-action'

export type Question = Schemas['InformationRequestDetails']

interface Answered {
  questionId: string
  answers: Schemas['AnswerSubmission']['answers']
}

export function useAnswer() {
  const api = useApi()
  return useAction(({ questionId, answers }: Answered, key) =>
    send(
      api.POST('/api/v1/information-requests/{request_id}/responses', {
        params: { path: { request_id: questionId }, header: { 'Idempotency-Key': key } },
        body: { answers },
      }),
    ),
  )
}
