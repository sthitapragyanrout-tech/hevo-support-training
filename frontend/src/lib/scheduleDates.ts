/** Calendar days of a weekly schedule ("2026-12-15"), shown as days, never as moments: the
 * server has already worked them out in the schedule's time zone, so they are read as plain
 * dates here and never shifted by this browser's zone. */

function parts(day: string): Date {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y, m - 1, d)
}

/** "Mon 15 Dec" */
export function formatDay(day: string): string {
  return parts(day).toLocaleDateString('en-GB', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  })
}

/** "8–12 Dec", or "29 Dec – 2 Jan" across months. */
export function formatRange(first: string, last: string): string {
  const a = parts(first)
  const b = parts(last)
  const month = (d: Date) => d.toLocaleDateString('en-GB', { month: 'short' })
  if (a.getMonth() === b.getMonth() && a.getFullYear() === b.getFullYear()) {
    return `${a.getDate()}–${b.getDate()} ${month(b)}`
  }
  return `${a.getDate()} ${month(a)} – ${b.getDate()} ${month(b)}`
}

/** Today in this browser, as "2026-12-15" (a default for date inputs). */
export function todayIso(): string {
  const d = new Date()
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
}
