/** A scheduled quiz (an opening time, a closing time and/or a time limit). The server enforces
 * every rule; this only says, in plain words, where the learner stands. */
export interface QuizSchedule {
  opensAt: number | null
  closesAt: number | null
  limitMinutes: number | null
}

export type Openness = 'locked' | 'open' | 'closed'

const time = (value: unknown): number | null => {
  if (typeof value !== 'string' || !value) return null
  const ms = Date.parse(value)
  return Number.isNaN(ms) ? null : ms
}

/** The schedule from a quiz's learner config, or null for an ordinary quiz. */
export function parseSchedule(config: Record<string, unknown>): QuizSchedule | null {
  if (config.scheduled !== true) return null
  const raw = (config.schedule ?? {}) as Record<string, unknown>
  const limit = raw.time_limit_minutes
  return {
    opensAt: time(raw.opens_at),
    closesAt: time(raw.closes_at),
    limitMinutes: typeof limit === 'number' ? limit : null,
  }
}

/** Before opening, during the window, or after closing (an unlock still running counts as open). */
export function openness(plan: QuizSchedule, now: number, unlockedUntil: number | null): Openness {
  if (unlockedUntil !== null && unlockedUntil > now) return 'open'
  if (plan.opensAt !== null && now < plan.opensAt) return 'locked'
  if (plan.closesAt !== null && now >= plan.closesAt) return 'closed'
  return 'open'
}

/** "12 Dec, 10:00 GMT+5:30" in the viewer's own time zone. */
export function formatWhen(ms: number): string {
  const d = new Date(ms)
  const day = d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  const clock = d.toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  })
  return `${day}, ${clock}`
}

/** "Opens 12 Dec, 10:00 IST · closes 12 Dec, 11:30 IST · 60 min" (the parts that are set). */
export function describeSchedule(plan: QuizSchedule): string {
  return [
    plan.opensAt !== null ? `Opens ${formatWhen(plan.opensAt)}` : null,
    plan.closesAt !== null ? `closes ${formatWhen(plan.closesAt)}` : null,
    plan.limitMinutes !== null ? `${plan.limitMinutes} min` : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

/** "42:07", or "1:05:09" past an hour. */
export function formatLeft(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const two = (n: number) => String(n).padStart(2, '0')
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`
}
