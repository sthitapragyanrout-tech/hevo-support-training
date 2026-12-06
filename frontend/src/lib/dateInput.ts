/** Converting between ISO moments and what a `datetime-local` input holds (in this browser's
 * time zone). */

/** "2026-12-12T10:00" (what a datetime-local input shows) for an ISO moment, in this browser's
 * time zone. */
export function toLocalInput(iso: unknown): string {
  if (typeof iso !== 'string' || !iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`
}

/** The ISO moment (UTC) for what a datetime-local input holds, read in this browser's zone. */
export function fromLocalInput(value: string): string | null {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d.toISOString()
}
