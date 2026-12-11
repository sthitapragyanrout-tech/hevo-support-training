import type { WeekPlan } from '../../lib/api'
import { formatDay, formatRange, todayIso } from '../../lib/scheduleDates'

type Week = WeekPlan['weeks'][number]

/** "Week 1 · 8–12 Dec", "Week 2 · 15–19 Dec · This week", "Week 3 · Opens Mon 22 Dec". A week
 * kept open after their start date moved later isn't called "this week" before its dates. */
export function weekHeading(week: Week, plan: WeekPlan, today: string = todayIso()): string {
  if (!week.open) return `Week ${week.number} · Opens ${formatDay(week.opens_on)}`
  const range = formatRange(week.opens_on, week.ends_on)
  return week.number === plan.current && week.opens_on <= today
    ? `Week ${week.number} · ${range} · This week`
    : `Week ${week.number} · ${range}`
}

/** The first of their weeks still to open, if any. */
export function nextWeek(plan: WeekPlan | null | undefined): Week | null {
  return plan?.weeks.find((w) => !w.open) ?? null
}

/** The week each module is in, by module id. */
export function weekByModule(plan: WeekPlan | null | undefined): Map<number, Week> {
  const out = new Map<number, Week>()
  for (const w of plan?.weeks ?? []) for (const m of w.modules) out.set(m, w)
  return out
}
