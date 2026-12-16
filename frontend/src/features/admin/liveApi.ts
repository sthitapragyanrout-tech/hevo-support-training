import { ApiError, getCookie, request } from '../../lib/api'
import type { ImpactPreview } from './adminApi'

const ADMIN = '/api/v1/admin/live'

const send = (method: string, body?: unknown): RequestInit => ({
  method,
  body: body === undefined ? undefined : JSON.stringify(body),
})

export type SessionStatus = 'upcoming' | 'in_progress' | 'ended'

export interface SessionMaterial {
  id: number
  kind: 'link' | 'video' | 'activity'
  title: string
  when: 'before' | 'after'
  url?: string
  description?: string
  /** An activity link: its first copy and type. */
  activity?: number
  activity_type?: 'mcq' | 'manual_sim' | null
  media_asset?: number
  video_url?: string
  poster_url?: string | null
  duration_seconds?: number | null
  /** Managers only: where the recording is in processing. */
  status?: 'uploaded' | 'processing' | 'ready' | 'failed'
  error?: string
  retryable?: boolean
}

/** A quiz or mentor-rated activity a session can link to, with what already decides when
 * learners can take it (the link itself decides nothing). */
export interface LinkableActivity {
  id: number
  title: string
  type: 'mcq' | 'manual_sim'
  module: string
  lesson: string
  timing: { opens_at: string | null; closes_at: string | null } | null
  hidden: 'manual' | 'until_open' | null
  linked: boolean
}

export interface LiveSessionRow {
  id: number
  title: string
  course: { id: number; title: string }
  module: { id: number; title: string } | null
  starts_at: string
  ends_at: string
  status: SessionStatus
  trainer: { id: number | null; name: string } | null
  groups: { id: number; name: string; linked: boolean }[]
  join_url: string
  can_edit: boolean
  can_delete: boolean
  materials_count?: number
  before?: SessionMaterial[]
  after?: SessionMaterial[]
}

export interface SessionOptions {
  courses: { id: number; title: string }[]
  is_admin: boolean
  modules?: { id: number; title: string }[]
  groups?: { id: number; name: string }[]
  trainers?: { id: number; name: string }[]
}

export interface SessionFields {
  course_id?: number
  title: string
  starts_at: string
  ends_at: string
  module_id: number | null
  join_url: string
  trainer_id?: number | null
  trainer_name?: string
  group_ids?: number[]
}

/** A session-group change: who gains it, who loses it, who stays switched off. */
export interface SessionGroupPreview {
  impact_token: string
  gaining: { enrollment_id: number; name: string; email: string; group: string | null }[]
  losing: {
    enrollment_id: number
    name: string
    email: string
    group: string | null
    past: boolean
    recordings: number
  }[]
  kept_off: { enrollment_id: number; name: string; email: string; group: string | null }[]
  unaffected_count: number
}

export interface PersonSession {
  id: number
  title: string
  starts_at: string
  ends_at: string
  in_group: boolean
  switched_off: boolean
  available: boolean
}

export const liveApi = {
  options: (courseId?: number) =>
    request<SessionOptions>(`${ADMIN}/options/${courseId ? `?course=${courseId}` : ''}`),
  sessions: (when: 'upcoming' | 'past', courseId?: number) =>
    request<{ results: LiveSessionRow[]; now: string }>(
      `${ADMIN}/sessions/?when=${when}${courseId ? `&course=${courseId}` : ''}`,
    ),
  session: (id: number | string) => request<LiveSessionRow>(`${ADMIN}/sessions/${id}/`),
  create: (body: SessionFields) =>
    request<LiveSessionRow>(`${ADMIN}/sessions/`, send('POST', body)),
  update: (id: number, body: Partial<SessionFields>) =>
    request<LiveSessionRow>(`${ADMIN}/sessions/${id}/`, send('PATCH', body)),
  remove: (id: number) => request<void>(`${ADMIN}/sessions/${id}/`, send('DELETE')),
  /** Without a token: the preview. */
  setGroups: (id: number, groupIds: number[], token?: string) =>
    request<{ preview: SessionGroupPreview & ImpactPreview; saved?: boolean }>(
      `${ADMIN}/sessions/${id}/groups/`,
      send('PUT', { group_ids: groupIds, impact_token: token }),
    ),
  addLink: (
    id: number,
    body: { when: 'before' | 'after'; title: string; url: string; description?: string },
  ) =>
    request<LiveSessionRow>(
      `${ADMIN}/sessions/${id}/materials/`,
      send('POST', { ...body, kind: 'link' }),
    ),
  linkable: (id: number) =>
    request<{ version: number | null; activities: LinkableActivity[] }>(
      `${ADMIN}/sessions/${id}/linkable/`,
    ),
  addActivity: (id: number, body: { title: string; activity: number }) =>
    request<LiveSessionRow>(
      `${ADMIN}/sessions/${id}/materials/`,
      send('POST', { ...body, when: 'after', kind: 'activity' }),
    ),
  updateMaterial: (
    id: number,
    materialId: number,
    body: { title?: string; url?: string; description?: string },
  ) =>
    request<LiveSessionRow>(
      `${ADMIN}/sessions/${id}/materials/${materialId}/`,
      send('PATCH', body),
    ),
  removeMaterial: (id: number, materialId: number) =>
    request<LiveSessionRow>(`${ADMIN}/sessions/${id}/materials/${materialId}/`, send('DELETE')),
  reorder: (id: number, when: 'before' | 'after', ids: number[]) =>
    request<LiveSessionRow>(`${ADMIN}/sessions/${id}/materials/order/`, send('PUT', { when, ids })),
  retry: (id: number, materialId: number) =>
    request<LiveSessionRow>(
      `${ADMIN}/sessions/${id}/recordings/${materialId}/retry/`,
      send('POST'),
    ),
  personSessions: (enrollmentId: number) =>
    request<{ sessions: PersonSession[] }>(`/api/v1/admin/enrollments/${enrollmentId}/sessions/`),
  setPersonSessions: (enrollmentId: number, off: number[]) =>
    request<{ sessions: PersonSession[] }>(
      `/api/v1/admin/enrollments/${enrollmentId}/sessions/`,
      send('POST', { off_session_ids: off }),
    ),
  /** Upload a recording with real progress (fetch can't report upload progress). */
  upload: (
    id: number,
    file: File,
    title: string,
    onProgress: (fraction: number) => void,
  ): Promise<LiveSessionRow> =>
    new Promise((resolve, reject) => {
      const form = new FormData()
      form.append('file', file)
      form.append('title', title)
      const xhr = new XMLHttpRequest()
      xhr.open('POST', `${ADMIN}/sessions/${id}/recordings/`)
      const token = getCookie('csrftoken')
      if (token) xhr.setRequestHeader('X-CSRFToken', token)
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(e.loaded / e.total)
      }
      xhr.onerror = () =>
        reject(new ApiError(0, 'The upload was interrupted. Check your connection and try again.'))
      xhr.onload = () => {
        let body: { detail?: string } = {}
        try {
          body = JSON.parse(xhr.responseText)
        } catch {
          // no JSON body
        }
        if (xhr.status >= 200 && xhr.status < 300) resolve(body as LiveSessionRow)
        else
          reject(
            new ApiError(
              xhr.status,
              body.detail ??
                (xhr.status === 413
                  ? 'That file is too large.'
                  : 'The upload didn’t work. Please try again.'),
            ),
          )
      }
      xhr.send(form)
    }),
}

/** "14 Dec · 10:00–11:00" in the viewer's time zone. */
export function sessionWhen(s: { starts_at: string; ends_at: string }): string {
  const start = new Date(s.starts_at)
  const end = new Date(s.ends_at)
  const day = start.toLocaleDateString('en-GB', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  })
  const time = (d: Date) => d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  const sameDay = start.toDateString() === end.toDateString()
  return sameDay
    ? `${day} · ${time(start)}–${time(end)}`
    : `${day} · ${time(start)} – ${end.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })} ${time(end)}`
}

export const STATUS_TEXT: Record<SessionStatus, string> = {
  upcoming: 'Upcoming',
  in_progress: 'On now',
  ended: 'Ended',
}

/** A datetime-local input value ("2026-12-14T10:00") as ISO with the browser's offset. */
export function withOffset(local: string): string {
  const d = new Date(local)
  const pad = (n: number) => String(Math.abs(n)).padStart(2, '0')
  const minutes = -d.getTimezoneOffset()
  const sign = minutes >= 0 ? '+' : '-'
  return `${local.length === 16 ? `${local}:00` : local}${sign}${pad(Math.trunc(minutes / 60))}:${pad(minutes % 60)}`
}

/** An ISO time as a datetime-local input value, in the browser's zone. */
export function toLocalInput(iso: string): string {
  const d = new Date(iso)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
