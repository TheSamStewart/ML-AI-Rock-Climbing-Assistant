import { useQuery } from '@tanstack/react-query'
import { getClimbAnalysis } from '@/api/getClimbAnalysis'
import { useRef, useState } from 'react'

//Make the API call and deal with polling/states with tanstack useQuery
//queryKey is used as an unique identifier for caching etc

export function useGetClimbAnalysis(task_id: string) {
  //When we made the first GET request for this task_id. Set in queryFn (not
  //during render) and keyed by task_id, so a new task starts a fresh timer.
  //Note: if TanStack ever pauses the first fetch (offline, once NetInfo is wired
  //into onlineManager), the timer won't start until the request goes out.

  const startedAtRef = useRef<{ taskId: string; at: number } | null>(null)

  //Which task_id timed out - timedOut resets by itself when task_id changes

  const [timedOutTaskId, setTimedOutTaskId] = useState<string | null>(null)

  const query = useQuery({
    queryKey: ['climbAnalysis', task_id],
    queryFn: () => {
      if (startedAtRef.current?.taskId !== task_id) {
        startedAtRef.current = { taskId: task_id, at: Date.now() }
      }
      return getClimbAnalysis(task_id)
    },

    refetchInterval: (query) => {
      const data = query.state.data
      const stillInProgress =
        !data || data.status === 'PENDING' || data.status === 'STARTED' || data.status === 'RETRY'

      //Stop polling after 120s - the LLM coaching call alone can take 30s+

      const startedAt = startedAtRef.current?.taskId === task_id ? startedAtRef.current.at : Date.now()
      const elapsed = Date.now() - startedAt

      if (elapsed >= 120000) {
        setTimedOutTaskId(task_id)
        return false
      }

      return stillInProgress ? 2000 : false
    },
  })

  //Passes the state to AnalysisResult

  return { ...query, timedOut: timedOutTaskId === task_id }
}
