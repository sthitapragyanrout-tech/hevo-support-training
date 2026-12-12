import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { DataTable } from '../../components/DataTable'
import { PageState } from '../../components/PageState'
import { liveApi } from './liveApi'
import { sessionColumns } from './sessionColumns'
import { SessionFormDialog } from './SessionFormDialog'
import { useQuery } from './useQuery'
import page from './enrollment.module.css'
import styles from './people.module.css'

const COLUMNS = sessionColumns(false)

/** A course's live sessions, on its admin page: upcoming or past, and a new one for it. */
export function CourseSessionsPanel({ courseId }: { courseId: number }) {
  const [when, setWhen] = useState<'upcoming' | 'past'>('upcoming')
  const [creating, setCreating] = useState(false)
  const navigate = useNavigate()
  const list = useQuery(() => liveApi.sessions(when, courseId), `live:${courseId}:${when}`)

  return (
    <section className={styles.section} aria-labelledby="live-sessions">
      <div className={page.head}>
        <h2 id="live-sessions">Live sessions</h2>
        <div role="group" aria-label="Which sessions">
          <button
            type="button"
            className="btn btn-sm"
            aria-pressed={when === 'upcoming'}
            onClick={() => setWhen('upcoming')}
          >
            Upcoming
          </button>{' '}
          <button
            type="button"
            className="btn btn-sm"
            aria-pressed={when === 'past'}
            onClick={() => setWhen('past')}
          >
            Past
          </button>{' '}
          <button type="button" className="btn btn-sm" onClick={() => setCreating(true)}>
            New session
          </button>
        </div>
      </div>
      <p className={styles.sub}>
        Calls a trainer runs for this course. Learners see the ones for their group; they never
        count towards progress.
      </p>
      {list.loading ? (
        <PageState kind="loading" />
      ) : list.error || !list.data ? (
        <PageState kind="error" title="Couldn’t load the sessions" onRetry={list.reload}>
          {list.error}
        </PageState>
      ) : (
        <DataTable
          label="Live sessions on this course"
          columns={COLUMNS}
          rows={list.data.results}
          rowKey={(s) => s.id}
          rowHref={(s) => `/admin/live/${s.id}`}
          empty={when === 'upcoming' ? 'No sessions coming up.' : 'No past sessions.'}
        />
      )}
      {creating && (
        <SessionFormDialog
          courseId={courseId}
          onClose={() => setCreating(false)}
          onDone={(s) => navigate(`/admin/live/${s.id}`)}
        />
      )}
    </section>
  )
}
