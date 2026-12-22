import { useEffect, useRef, useState } from 'react'
import { useMatch } from 'react-router-dom'

import { onNotFound, progressApi, type MovedTo } from '../../lib/api'

export const movedPath = (to: MovedTo) =>
  `/courses/${to.version_id}${to.lesson_id != null ? `/lessons/${to.lesson_id}` : ''}`

interface Answer {
  courseId: string
  moved: MovedTo | null
  checking: boolean
}

/** Whether the learner was moved to a newer version of this course since the page was opened, and
 * where the same lesson is there. Asked only when the server refuses something as "not found",
 * which is how the version they left answers everything. */
export function useCourseMoved(courseId: string, enabled: boolean) {
  const [answer, setAnswer] = useState<Answer | null>(null)
  const lessonId = useMatch('/courses/:courseId/lessons/:nodeId')?.params.nodeId ?? null
  const lesson = useRef(lessonId)
  useEffect(() => {
    lesson.current = lessonId
  }, [lessonId])

  useEffect(() => {
    if (!enabled || !/^\d+$/.test(courseId)) return
    let gone = false
    let settled = false // asking now, or already known to have moved
    const stop = onNotFound(() => {
      if (settled) return
      settled = true
      setAnswer({ courseId, moved: null, checking: true })
      progressApi
        .movedTo(courseId, lesson.current)
        .then((r) => r.moved_to ?? null)
        // Couldn't ask: the refusal itself is still shown, and the next one asks again.
        .catch(() => null)
        .then((moved) => {
          if (gone) return
          settled = moved !== null
          setAnswer({ courseId, moved, checking: false })
        })
    })
    return () => {
      gone = true
      stop()
    }
  }, [courseId, enabled])

  // An answer belongs to one version; arriving at the new one starts clean.
  const mine = answer?.courseId === courseId ? answer : null
  return { moved: mine?.moved ?? null, checking: mine?.checking ?? false }
}
