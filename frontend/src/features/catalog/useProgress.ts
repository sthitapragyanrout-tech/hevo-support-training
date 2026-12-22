import { useCallback, useEffect, useMemo, useState } from 'react'

import {
  progressApi,
  type ActivityState,
  type Answer,
  type AttemptResult,
  type AttemptSession,
  type QuizRunSummary,
  type AttemptSummary,
  type WatchBody,
  type WatchReply,
  type RatedSummary,
  type SimSummary,
  type WatchSummary,
  type DebugLabItem,
  type LearnerLiveSession,
  type WeekPlan,
} from '../../lib/api'

export interface Progress {
  /** False in an author's preview and while loading: nothing is recorded,
   * and the UI falls back to the calm "Not started" presentation. */
  available: boolean
  /** Ids of lessons the learner has completed. Module/course progress is
   * always derived from this. */
  completed: Set<number>
  /** Lessons moved past while a mentor's rating is still awaited: open for what follows, but
   * not complete (and never counted as such) until it passes. */
  awaiting: Set<number>
  activities: Record<number, ActivityState>
  /** Tries so far on scored activities (quizzes), by activity id. */
  attempts: Record<number, AttemptSummary>
  /** How much of each started video has been verifiably watched, by activity id. */
  watch: Record<number, WatchSummary>
  /** Practice tickets opened so far, by activity id. */
  sim: Record<number, SimSummary>
  /** Mentor-rated simulations opened so far, by activity id. */
  rated: Record<number, RatedSummary>
  /** Scheduled quizzes: an attempt in progress and any unlock, by activity id. */
  quizRuns: Record<number, QuizRunSummary>
  /** Debug Lab activities: what Debug Lab last reported, by activity id (empty until connected). */
  debugLab: Record<number, DebugLabItem>
  /** Re-read progress from the server (after something finished elsewhere). */
  refresh: () => Promise<void>
  /** Show "Reset attempts" (testing only; the server decides). */
  canResetAttempts: boolean
  /** `sequential`: lessons unlock in order. */
  learningOrder: 'free' | 'sequential'
  /** What stands between the learner and this lesson, or null if it is open. A lock with no
   * lesson named waits on something not shown yet. */
  lockOf: (lessonId: number) => LessonLock | null
  /** Everything open is done; what comes next isn't shown yet. */
  caughtUp?: boolean
  /** Lessons open but not complete: a quiz in them needs another try. */
  retake?: Set<number>
  /** The learner's weeks, when the course has a weekly schedule. */
  schedule?: WeekPlan | null
  /** Live sessions they see, each placed (module, week, or neither). */
  liveSessions?: LearnerLiveSession[]
  /** The server's idea of what to do next (open, unfinished, required first). */
  nextLessonId: number | null
  /** A plain-language problem from the last action, if any. */
  error: string | null
  startActivity: (id: number) => Promise<void>
  completeActivity: (id: number) => Promise<void>
  uncompleteActivity: (id: number) => Promise<void>
  /** Judged by the server; resolves with the result, rejects with a readable message. */
  submitAttempt: (
    id: number,
    answers: Answer[],
    session?: AttemptSession,
    auto?: boolean,
  ) => Promise<AttemptResult>
  /** Forget the learner's tries so the activity can be taken again. */
  resetAttempts: (id: number) => Promise<void>
  /** Send a player heartbeat. The server alone decides what counts, and when a
   * video is finished — this just shows its answer. Rejects with a readable
   * message (and an HTTP status on `ApiError`). */
  sendWatch: (id: number, body: WatchBody, keepalive?: boolean) => Promise<WatchReply>
  completeLesson: (id: number) => Promise<void>
  uncompleteLesson: (id: number) => Promise<void>
  clearError: () => void
}

export interface LessonLock {
  blockedBy: number | null
  title: string | null
  /** The day its week opens, when it waits for a weekly schedule ("2026-12-15"). */
  opensOn?: string | null
}

interface Snapshot {
  versionId: number | null
  completed: Set<number>
  awaiting: Set<number>
  activities: Record<number, ActivityState>
  attempts: Record<number, AttemptSummary>
  watch: Record<number, WatchSummary>
  sim: Record<number, SimSummary>
  rated: Record<number, RatedSummary>
  quizRuns: Record<number, QuizRunSummary>
  debugLab: Record<number, DebugLabItem>
  canReset: boolean
  learningOrder: 'free' | 'sequential'
  locked: Record<number, LessonLock>
  nextLessonId: number | null
  caughtUp: boolean
  retake: Set<number>
  schedule: WeekPlan | null
  liveSessions: LearnerLiveSession[]
  loaded: boolean
}

const EMPTY: Snapshot = {
  versionId: null,
  completed: new Set(),
  awaiting: new Set(),
  activities: {},
  attempts: {},
  watch: {},
  sim: {},
  rated: {},
  quizRuns: {},
  debugLab: {},
  canReset: false,
  learningOrder: 'free',
  locked: {},
  nextLessonId: null,
  caughtUp: false,
  retake: new Set(),
  schedule: null,
  liveSessions: [],
  loaded: false,
}

const noop = async () => {}

/** Nothing recorded, nothing possible — used in preview and before data loads. */
export const INERT_PROGRESS: Progress = {
  available: false,
  completed: new Set(),
  awaiting: new Set(),
  activities: {},
  attempts: {},
  watch: {},
  sim: {},
  rated: {},
  quizRuns: {},
  debugLab: {},
  refresh: noop,
  canResetAttempts: false,
  learningOrder: 'free',
  lockOf: () => null,
  nextLessonId: null,
  error: null,
  startActivity: noop,
  completeActivity: noop,
  uncompleteActivity: noop,
  submitAttempt: () => Promise.reject(new Error('Progress isn’t recorded here.')),
  resetAttempts: noop,
  sendWatch: () => Promise.reject(new Error('Progress isn’t recorded here.')),
  completeLesson: noop,
  uncompleteLesson: noop,
  clearError: () => {},
}

/** The learner's progress in one published course (by version id). Actions
 * update the screen immediately and are rolled back, with a readable message,
 * if the server says no. Pass `enabled: false` for an author's preview. */
export function useProgress(versionId: number | null, enabled = true): Progress {
  const [raw, setState] = useState<Snapshot>(EMPTY)
  // A snapshot belongs to one course; moving to another starts clean.
  const state = raw.versionId === versionId ? raw : EMPTY
  // So does an error: the course left behind may still be failing after the page has moved on.
  const [problem, setProblem] = useState<{ versionId: number | null; message: string } | null>(null)
  const error = problem?.versionId === versionId ? problem.message : null
  const setError = useCallback(
    (message: string | null) => setProblem(message === null ? null : { versionId, message }),
    [versionId],
  )
  const live = enabled && versionId != null

  const refresh = useCallback(async () => {
    if (versionId == null) return
    const data = await progressApi.course(versionId)
    setState({
      versionId,
      completed: new Set(data.completed_lessons),
      awaiting: new Set(data.awaiting_review_lessons ?? []),
      activities: Object.fromEntries(
        Object.entries(data.activities).map(([id, s]) => [Number(id), s]),
      ),
      attempts: Object.fromEntries(
        Object.entries(data.attempts ?? {}).map(([id, a]) => [Number(id), a]),
      ),
      watch: Object.fromEntries(Object.entries(data.watch ?? {}).map(([id, w]) => [Number(id), w])),
      sim: Object.fromEntries(Object.entries(data.sim ?? {}).map(([id, v]) => [Number(id), v])),
      rated: Object.fromEntries(Object.entries(data.rated ?? {}).map(([id, v]) => [Number(id), v])),
      quizRuns: Object.fromEntries(
        Object.entries(data.quiz_runs ?? {}).map(([id, v]) => [Number(id), v]),
      ),
      debugLab: Object.fromEntries(
        Object.entries(data.debug_lab ?? {}).map(([id, v]) => [Number(id), v]),
      ),
      canReset: data.can_reset_attempts === true,
      learningOrder: data.learning_order ?? 'free',
      locked: Object.fromEntries(
        Object.entries(data.locked ?? {}).map(([id, l]) => [
          Number(id),
          { blockedBy: l.blocked_by, title: l.blocked_by_title, opensOn: l.opens_on ?? null },
        ]),
      ),
      nextLessonId: data.next_lesson_id ?? null,
      caughtUp: data.caught_up === true,
      retake: new Set(data.retake_lessons ?? []),
      schedule: data.schedule ?? null,
      liveSessions: data.live_sessions ?? [],
      loaded: true,
    })
  }, [versionId])

  useEffect(() => {
    if (!live) return
    refresh().catch(() => setError('We couldn’t load your progress. Refresh to try again.'))
  }, [live, refresh, setError])

  return useMemo<Progress>(() => {
    if (!live) return INERT_PROGRESS

    async function attempt(
      optimistic: (s: Snapshot) => Snapshot,
      call: () => Promise<unknown>,
      { reconcile }: { reconcile: boolean },
    ) {
      let before: Snapshot | undefined
      setError(null)
      setState((s) => {
        before = s
        return optimistic(s)
      })
      try {
        await call()
        if (reconcile) await refresh()
      } catch (err) {
        if (before) setState(before)
        setError(err instanceof Error ? err.message : 'Something went wrong. Please try again.')
      }
    }

    const setActivity = (id: number, next: ActivityState | undefined) => (s: Snapshot) => {
      const activities = { ...s.activities }
      if (next) activities[id] = next
      else delete activities[id]
      return { ...s, activities }
    }

    return {
      available: state.loaded,
      completed: state.completed,
      awaiting: state.awaiting,
      activities: state.activities,
      attempts: state.attempts,
      watch: state.watch,
      sim: state.sim,
      rated: state.rated,
      quizRuns: state.quizRuns,
      debugLab: state.debugLab,
      refresh,
      canResetAttempts: state.canReset,
      learningOrder: state.learningOrder,
      lockOf: (lessonId) => state.locked[lessonId] ?? null,
      nextLessonId: state.nextLessonId,
      caughtUp: state.caughtUp,
      retake: state.retake,
      schedule: state.schedule,
      liveSessions: state.liveSessions,
      error,
      clearError: () => setError(null),
      startActivity: (id) =>
        attempt(
          (s) => (s.activities[id] ? s : setActivity(id, 'started')(s)),
          () => progressApi.startActivity(id),
          { reconcile: false },
        ),
      completeActivity: (id) =>
        attempt(setActivity(id, 'completed'), () => progressApi.completeActivity(id), {
          reconcile: false,
        }),
      // The server may reopen the lesson this activity belonged to, so re-read.
      uncompleteActivity: (id) =>
        attempt(setActivity(id, 'started'), () => progressApi.uncompleteActivity(id), {
          reconcile: true,
        }),
      submitAttempt: async (id, answers, session, auto) => {
        // No optimistic guess: the server decides whether this passed.
        const result = await progressApi.submitAttempt(id, answers, session, auto)
        setState((s) => {
          const before = s.attempts[id]
          // Written answers still to be marked: a try is taken, but there is no score yet.
          const attempts = {
            ...s.attempts,
            [id]: result.held
              ? {
                  // Held (a scheduled quiz): a try was taken, and nothing more is known yet.
                  count: (before?.count ?? 0) + 1,
                  best_score: null,
                  last_score: null,
                  attempts_left: result.attempts_left,
                  held: true,
                  stage: result.stage,
                }
              : result.pending
                ? {
                    count: before?.count ?? 0,
                    best_score: before?.best_score ?? 0,
                    last_score: before?.last_score ?? 0,
                    attempts_left: result.attempts_left,
                    pending: true,
                  }
                : {
                    count: (before?.count ?? 0) + 1,
                    best_score: Math.max(before?.best_score ?? 0, result.score ?? 0),
                    last_score: result.score ?? 0,
                    attempts_left: result.attempts_left,
                  },
          }
          return {
            ...s,
            attempts,
            activities: { ...s.activities, [id]: result.state },
          }
        })
        return result
      },
      sendWatch: async (id, body, keepalive = false) => {
        const reply = await progressApi.watch(id, body, keepalive)
        setState((s) => ({
          ...s,
          watch: {
            ...s.watch,
            [id]: {
              watched_fraction: reply.watched_fraction,
              position: reply.position,
            },
          },
          activities: reply.state ? { ...s.activities, [id]: reply.state } : s.activities,
        }))
        // Finishing may change what the lesson is waiting for.
        if (reply.completed && state.activities[id] !== 'completed') void refresh()
        return reply
      },
      resetAttempts: async (id) => {
        await progressApi.resetAttempts(id)
        // The lesson may have been reopened, so take the server's word for it.
        await refresh()
      },
      completeLesson: (id) =>
        attempt(
          // Whether it is complete, or only open while a rating is awaited, is the server's
          // call, so show nothing until it has answered.
          (s) => s,
          () => progressApi.completeLesson(id),
          // The server decides what this unlocked.
          { reconcile: true },
        ),
      uncompleteLesson: (id) =>
        attempt(
          (s) => {
            const completed = new Set(s.completed)
            completed.delete(id)
            return { ...s, completed }
          },
          () => progressApi.uncompleteLesson(id),
          { reconcile: true },
        ),
    }
  }, [live, state, error, refresh, setError])
}

/** Has the learner done anything in this course yet? Progress UI (bars,
 * counts, "Continue learning") appears only once the answer is yes. */
export function hasStarted(progress: Progress): boolean {
  return (
    progress.available &&
    (progress.completed.size > 0 || Object.keys(progress.activities).length > 0)
  )
}
