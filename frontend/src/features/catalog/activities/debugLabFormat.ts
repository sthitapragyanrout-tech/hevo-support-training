import type { DebugLabItem } from '../../../lib/api'

/** Debug Lab's sources and parts, as it names them (kept in step with the server's list). */
export const DEBUG_LAB_SOURCES: Record<string, string> = {
  mysql: 'MySQL',
  postgres: 'PostgreSQL',
  mssql: 'SQL Server',
  mongodb: 'MongoDB',
  rest_api: 'REST API',
  gsheets: 'Google Sheets',
  gdrive: 'Google Drive',
  s3: 'Amazon S3',
  platform: 'Models & dbt',
}

export const DEBUG_LAB_PARTS: Record<string, string> = {
  A: 'Level 1: Debug with logs and docs',
  B: 'Level 2: Debug with internal tools',
}

/** Sources with no Part B in Debug Lab. */
export const PART_A_ONLY = new Set(['gsheets', 'gdrive', 's3'])

/** "MySQL, Level 1: Debug with logs and docs" from an activity's config (or a reported item). */
export function debugLabWhere(config: { source?: unknown; part?: unknown }): string {
  const source = typeof config.source === 'string' ? config.source : ''
  const part = typeof config.part === 'string' ? config.part : ''
  const name = DEBUG_LAB_SOURCES[source] ?? source
  const partName = DEBUG_LAB_PARTS[part]
  if (!name) return 'Debug Lab'
  return part ? `${name}, ${partName ?? `Part ${part}`}` : name
}

/** Where the work stands, in a few words. `undefined` = nothing reported (or not connected). */
export function debugLabStatus(item: DebugLabItem | undefined, completed: boolean): string {
  if (completed) return 'Complete'
  if (!item || item.total == null) return 'Not started'
  if (item.status === 'not_open') return 'Not open in Debug Lab yet'
  if (item.done === 0) return 'Not started'
  return `${item.done} of ${item.total} incident${item.total === 1 ? '' : 's'} submitted`
}

/** The trainer's score on graded incidents, e.g. "75% · 2 graded", or null when there is none
 * to show (nothing graded, or hidden from the learner). */
export function debugLabScore(item: DebugLabItem | undefined): string | null {
  if (!item || item.score == null) return null
  return `${Math.round(item.score * 100)}% · ${item.graded} graded`
}

/** The tool's launch endpoint, which signs the person into Debug Lab at this activity's lab. */
export function debugLabLaunch(activityId: number): string {
  return `/api/v1/debug-lab/launch/?activity=${activityId}`
}

/** "42m" or "1h 05m"; null for no time. */
export function formatMinutes(m: number | null | undefined): string | null {
  if (m == null) return null
  return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m` : `${m}m`
}

/** Staff line for an incident's time: "took 42m · average 1h 02m · faster". */
export function incidentTime(i: {
  minutes?: number | null
  wait_minutes?: number | null
  avg_minutes?: number | null
  pace?: string | null
}): string {
  const took = formatMinutes(i.minutes)
  if (!took) return ''
  const wait = formatMinutes(i.wait_minutes)
  const avg = formatMinutes(i.avg_minutes)
  const pace = i.pace ? { faster: 'faster', average: 'around average', slower: 'slower' }[i.pace] : null
  return [`${took} working`, wait && `${wait} waiting for Hevo`, avg && `average ${avg}`, pace]
    .filter(Boolean)
    .join(' · ')
}
