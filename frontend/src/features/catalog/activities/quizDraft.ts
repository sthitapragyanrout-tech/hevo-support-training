import type { Answer } from '../../../lib/api'
import type { AwayState } from './awayTracker'

/** Answers typed but not yet submitted, kept in this browser so a reload or a closed tab doesn't
 * lose them. One draft per person and quiz; cleared on submit. Storage can be missing, full or
 * blocked (private windows), so every access is guarded and the quiz works without it. */
export interface QuizDraft {
  picks: Answer[]
  step: number
  /** The exam-mode record so far, so a reload can't wipe it. */
  t?: AwayState
  savedAt: number
}

const VERSION = 1
/** A draft older than this is dropped rather than offered. */
const MAX_AGE_MS = 14 * 24 * 60 * 60 * 1000

export const draftKey = (userId: number, activityId: number) => `quiz-draft:${userId}:${activityId}`

function isAnswer(value: unknown): value is Answer {
  return (
    typeof value === 'string' ||
    (Array.isArray(value) && value.every((v) => Number.isInteger(v) && v >= 0))
  )
}

function isAway(value: unknown): value is AwayState {
  if (!value || typeof value !== 'object') return false
  const v = value as Partial<AwayState>
  return (v.status === 'present' || v.status === 'away') && Array.isArray(v.trips)
}

/** The saved draft, if it still fits this quiz (same number of questions) and isn't stale. */
export function loadDraft(key: string, questionCount: number, now = Date.now()): QuizDraft | null {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    const data = JSON.parse(raw) as Record<string, unknown>
    const picks = data.picks
    if (
      data.v !== VERSION ||
      !Array.isArray(picks) ||
      picks.length !== questionCount ||
      !picks.every(isAnswer) ||
      typeof data.savedAt !== 'number' ||
      now - data.savedAt > MAX_AGE_MS
    ) {
      return null
    }
    const step = Number.isInteger(data.step) ? (data.step as number) : 0
    return {
      picks,
      step: Math.min(Math.max(step, 0), questionCount - 1),
      t: isAway(data.t) ? data.t : undefined,
      savedAt: data.savedAt,
    }
  } catch {
    return null
  }
}

export function saveDraft(key: string, draft: Omit<QuizDraft, 'savedAt'>, now = Date.now()) {
  try {
    window.localStorage.setItem(key, JSON.stringify({ v: VERSION, ...draft, savedAt: now }))
  } catch {
    // Nowhere to keep it: the quiz still works, a reload just starts over.
  }
}

export function clearDraft(key: string) {
  try {
    window.localStorage.removeItem(key)
  } catch {
    // Nothing to clear.
  }
}
