import { useState } from 'react'
import { problemOf } from './words'

/** What both upload forms do with the file. */
export function useChosenFile() {
  const [file, setFile] = useState<File | null>(null)
  const [error, setError] = useState<string>()
  const [progress, setProgress] = useState(0)
  return {
    file,
    error,
    progress,
    setProgress,
    choose: (next: File | null) => {
      setFile(next)
      setError(next ? problemOf(next) : undefined)
    },
    /** Shows what is wrong, if something is. */
    check: () => {
      const problem = problemOf(file)
      setError(problem)
      return problem === undefined
    },
  }
}
