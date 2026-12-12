import { useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { DataTable } from '../../components/DataTable'
import { PageState } from '../../components/PageState'
import { AdminPage, Toolbar } from './AdminPage'
import { liveApi } from './liveApi'
import { sessionColumns } from './sessionColumns'
import { SessionFormDialog } from './SessionFormDialog'
import { useQuery } from './useQuery'

const columns = sessionColumns(true)

/** Live sessions: trainer-led calls on a course, with links and recordings. */
export function LiveSessionsPage() {
  const [when, setWhen] = useState<'upcoming' | 'past'>('upcoming')
  const [creating, setCreating] = useState(false)
  const navigate = useNavigate()
  const list = useQuery(() => liveApi.sessions(when), `live:${when}`)

  return (
    <AdminPage
      eyebrow="Content"
      title="Live sessions"
      hint="Calls a trainer runs for a course. Learners see the sessions for their group, with the join link until it ends and the recordings after."
      actions={
        <button type="button" className="btn btn-primary" onClick={() => setCreating(true)}>
          New session
        </button>
      }
    >
      <Toolbar>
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
          </button>
        </div>
      </Toolbar>
      {list.loading ? (
        <PageState kind="loading" />
      ) : list.error || !list.data ? (
        <PageState kind="error" title="Couldn’t load the sessions" onRetry={list.reload}>
          {list.error}
        </PageState>
      ) : (
        <DataTable
          label="Live sessions"
          columns={columns}
          rows={list.data.results}
          rowKey={(s) => s.id}
          rowHref={(s) => `/admin/live/${s.id}`}
          empty={when === 'upcoming' ? 'No sessions coming up.' : 'No past sessions.'}
        />
      )}
      {creating && (
        <SessionFormDialog
          onClose={() => setCreating(false)}
          onDone={(s) => navigate(`/admin/live/${s.id}`)}
        />
      )}
    </AdminPage>
  )
}
