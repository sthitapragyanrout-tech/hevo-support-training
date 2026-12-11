import { useState } from 'react'

import { ApiError } from '../../lib/api'
import type { ImpactPreview, ImpactWork } from './adminApi'

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** "3 of 5 lessons done, 2 quiz attempts", or "Nothing done yet". */
export function workText(w: ImpactWork | null | undefined): string {
  if (!w) return 'Nothing done yet'
  const parts = []
  if (w.lessons_done > 0) parts.push(`${w.lessons_done} of ${w.lessons_total} lessons done`)
  if (w.quiz_attempts > 0) parts.push(plural(w.quiz_attempts, 'quiz attempt', 'quiz attempts'))
  if (w.tickets_finished > 0)
    parts.push(plural(w.tickets_finished, 'practice ticket', 'practice tickets'))
  if (w.videos_watched > 0) parts.push(plural(w.videos_watched, 'video watched', 'videos watched'))
  return parts.length ? parts.join(', ') : 'Nothing done yet'
}

/** Preview, then confirm with its token; a 409 with a fresh preview replaces it. */
export function useImpact<T>(
  run: (token?: string) => Promise<{ preview?: ImpactPreview; saved?: boolean } & T>,
) {
  return useImpactFor<ImpactPreview>(run)
}

/** The same, for a preview of another shape (the bulk module change). */
export function useImpactFor<P extends { impact_token: string }>(
  run: (token?: string) => Promise<{ preview?: P; saved?: boolean }>,
) {
  const [preview, setPreview] = useState<P | null>(null)
  const [changed, setChanged] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function look() {
    setBusy(true)
    setProblem(null)
    setChanged(false)
    try {
      const answer = await run()
      setPreview(answer.preview ?? null)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t work out what changes.')
    } finally {
      setBusy(false)
    }
  }

  /** True once saved. */
  async function confirm(): Promise<boolean> {
    if (!preview) return false
    setBusy(true)
    setProblem(null)
    try {
      await run(preview.impact_token)
      return true
    } catch (err) {
      const body = err instanceof ApiError ? (err.body as { preview?: P }) : null
      if (err instanceof ApiError && err.status === 409 && body?.preview) {
        setPreview(body.preview)
        setChanged(true)
      } else {
        setProblem(err instanceof Error ? err.message : 'That didn’t save. Please try again.')
      }
      return false
    } finally {
      setBusy(false)
    }
  }

  return {
    preview,
    changed,
    busy,
    problem,
    look,
    confirm,
    back: () => {
      setPreview(null)
      setChanged(false)
    },
  }
}
