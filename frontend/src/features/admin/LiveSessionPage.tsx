import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import { ApiError } from '../../lib/api'
import { useCan } from '../../lib/capabilities'
import { CAN } from '../../lib/capabilityKeys'
import { ConfirmDialog } from '../studio/ConfirmDialog'
import { AdminPage } from './AdminPage'
import {
  liveApi,
  sessionWhen,
  STATUS_TEXT,
  type LiveSessionRow,
  type SessionGroupPreview,
  type SessionMaterial,
} from './liveApi'
import { LinkActivityDialog } from './LinkActivityDialog'
import { SessionFormDialog } from './SessionFormDialog'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

/** One live session: its details, who sees it, and its links and recordings. */
export function LiveSessionPage() {
  const { sessionId = '' } = useParams()
  // The course's admin page is for those who author or publish courses.
  const canAuthor = useCan(CAN.authorContent)
  const canPublish = useCan(CAN.publishCourse)
  const canSeeCourse = canAuthor || canPublish
  const navigate = useNavigate()
  const loaded = useQuery(() => liveApi.session(sessionId), `live-session:${sessionId}`)
  const [shown, setShown] = useState<LiveSessionRow | null>(null)
  const [dialog, setDialog] = useState<'edit' | 'groups' | 'delete' | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const session = shown ?? loaded.data

  async function run(work: () => Promise<LiveSessionRow>, done: string) {
    setProblem(null)
    try {
      setShown(await work())
      setMessage(done)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t work.')
      setMessage(null)
    }
  }

  if (loaded.loading) return <PageState kind="loading" />
  if (loaded.error || !session)
    return (
      <PageState kind="error" title="Couldn’t load the session" onRetry={loaded.reload}>
        {loaded.error}
      </PageState>
    )

  return (
    <AdminPage
      eyebrow="Live sessions"
      title={session.title}
      hint={`${session.course.title} · ${sessionWhen(session)} · ${STATUS_TEXT[session.status]}`}
      actions={
        <>
          {canSeeCourse && (
            <Link className="btn" to={`/admin/courses/${session.course.id}`}>
              Course
            </Link>
          )}
          <Link className="btn" to="/admin/live">
            All sessions
          </Link>
          {session.can_edit && (
            <button type="button" className="btn" onClick={() => setDialog('edit')}>
              Edit
            </button>
          )}
          {session.can_delete && (
            <button type="button" className="btn" onClick={() => setDialog('delete')}>
              Delete
            </button>
          )}
        </>
      }
    >
      {message && (
        <p className={page.saved} role="status">
          {message}
        </p>
      )}
      {problem && (
        <p className={styles.problem} role="alert">
          {problem}
        </p>
      )}
      <section className={styles.section} aria-labelledby="details">
        <h2 id="details">Details</h2>
        <ul className={styles.rows}>
          <li>
            <div>
              <strong>Trainer</strong>
              <p className={styles.sub}>{session.trainer?.name ?? 'No one yet'}</p>
            </div>
          </li>
          <li>
            <div>
              <strong>Shown under</strong>
              <p className={styles.sub}>{session.module?.title ?? 'Its date'}</p>
            </div>
          </li>
          <li>
            <div>
              <strong>Join link</strong>
              <p className={styles.sub}>
                {session.join_url || 'None yet'}
                {session.join_url && ' · learners see it until the session ends'}
              </p>
            </div>
          </li>
          <li>
            <div>
              <strong>Who sees it</strong>
              <p className={styles.sub}>
                {session.groups.length === 0
                  ? 'Everyone on the course'
                  : session.groups
                      .map((g) =>
                        g.linked ? g.name : `${g.name} (no longer includes this course)`,
                      )
                      .join(', ')}
                . Someone can also have it switched off on the Enrollments page.
              </p>
            </div>
            {session.can_edit && (
              <button type="button" className="btn btn-sm" onClick={() => setDialog('groups')}>
                Change…
              </button>
            )}
          </li>
        </ul>
      </section>

      {(['before', 'after'] as const).map((when) => (
        <Materials
          key={when}
          when={when}
          session={session}
          onChange={(work, done) => void run(work, done)}
        />
      ))}

      {dialog === 'edit' && (
        <SessionFormDialog
          session={session}
          onClose={() => setDialog(null)}
          onDone={(s) => {
            setShown(s)
            setDialog(null)
            setMessage('Saved.')
          }}
        />
      )}
      {dialog === 'groups' && (
        <SessionGroupsDialog
          session={session}
          onClose={() => setDialog(null)}
          onDone={() => {
            setDialog(null)
            setShown(null)
            setMessage('Saved who sees it.')
            loaded.reload()
          }}
        />
      )}
      {dialog === 'delete' && (
        <ConfirmDialog
          title="Delete this session?"
          confirmLabel="Delete"
          onCancel={() => setDialog(null)}
          onConfirm={() =>
            void liveApi
              .remove(session.id)
              .then(() => navigate('/admin/live'))
              .catch((err: unknown) => {
                setDialog(null)
                setProblem(err instanceof Error ? err.message : 'We couldn’t delete it.')
              })
          }
        >
          Learners stop seeing it and its links. Uploaded recordings are kept as videos, but they
          are no longer shown here.
        </ConfirmDialog>
      )}
    </AdminPage>
  )
}

function Materials({
  when,
  session,
  onChange,
}: {
  when: 'before' | 'after'
  session: LiveSessionRow
  onChange: (work: () => Promise<LiveSessionRow>, done: string) => void
}) {
  const items = (when === 'before' ? session.before : session.after) ?? []
  const [title, setTitle] = useState('')
  const [url, setUrl] = useState('')
  const [description, setDescription] = useState('')
  const [linking, setLinking] = useState(false)
  const [file, setFile] = useState<File | null>(null)
  const [progress, setProgress] = useState<number | null>(null)
  const id = session.id
  const label = when === 'before' ? 'Before the session' : 'After the session'

  function move(index: number, by: -1 | 1) {
    const ids = items.map((m) => m.id)
    const [taken] = ids.splice(index, 1)
    ids.splice(index + by, 0, taken)
    onChange(() => liveApi.reorder(id, when, ids), 'Order saved.')
  }

  return (
    <section className={styles.section} aria-label={label}>
      <h2>{label}</h2>
      {items.length === 0 ? (
        <p className={styles.sub}>Nothing yet.</p>
      ) : (
        <ul className={styles.rows}>
          {items.map((m, i) => (
            <li key={m.id}>
              <div>
                <strong>{m.title}</strong>
                <p className={styles.sub}>{materialText(m)}</p>
              </div>
              {session.can_edit && (
                <span className={page.rowActions}>
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-label={`Move ${m.title} up`}
                    disabled={i === 0}
                    onClick={() => move(i, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-label={`Move ${m.title} down`}
                    disabled={i === items.length - 1}
                    onClick={() => move(i, 1)}
                  >
                    ↓
                  </button>
                  {m.status === 'failed' && m.retryable && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => onChange(() => liveApi.retry(id, m.id), 'Trying again.')}
                    >
                      Retry
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() =>
                      onChange(() => liveApi.removeMaterial(id, m.id), `Removed ${m.title}.`)
                    }
                  >
                    Remove
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {session.can_edit && (
        <div className={page.addRow}>
          <input
            className="input"
            aria-label={`${label}: link title`}
            placeholder="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <input
            className="input"
            aria-label={`${label}: link address`}
            placeholder="https://"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />
          <input
            className="input"
            aria-label={`${label}: link description (optional)`}
            placeholder="Description (optional)"
            maxLength={500}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-sm"
            disabled={!title.trim() || !url.trim()}
            onClick={() => {
              onChange(
                () => liveApi.addLink(id, { when, title, url, description }),
                `Added ${title}.`,
              )
              setTitle('')
              setUrl('')
              setDescription('')
            }}
          >
            Add link
          </button>
        </div>
      )}
      {session.can_edit && when === 'after' && (
        <div className={page.addRow}>
          <button type="button" className="btn btn-sm" onClick={() => setLinking(true)}>
            Add a quiz or activity
          </button>
        </div>
      )}
      {linking && (
        <LinkActivityDialog
          session={session}
          onClose={() => setLinking(false)}
          onAdd={(body) => {
            setLinking(false)
            onChange(() => liveApi.addActivity(id, body), `Added ${body.title}.`)
          }}
        />
      )}
      {session.can_edit && when === 'after' && (
        <div className={page.addRow}>
          <input
            type="file"
            accept="video/*"
            aria-label="Recording file"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          />
          <button
            type="button"
            className="btn btn-sm"
            disabled={!file || progress !== null}
            onClick={() => {
              if (!file) return
              setProgress(0)
              onChange(
                () =>
                  liveApi.upload(id, file, title.trim() || file.name, setProgress).finally(() => {
                    setProgress(null)
                    setFile(null)
                  }),
                'Uploaded. It plays for learners once it is processed.',
              )
            }}
          >
            {progress === null ? 'Upload recording' : `Uploading… ${Math.round(progress * 100)}%`}
          </button>
        </div>
      )}
    </section>
  )
}

function materialText(m: SessionMaterial): string {
  if (m.kind === 'link') return m.description ? `${m.url ?? ''} · ${m.description}` : (m.url ?? '')
  if (m.kind === 'activity')
    return m.activity_type === 'manual_sim'
      ? 'Mentor-rated activity of this course · learners hand in their work there'
      : 'Quiz of this course · opens by its own lesson and quiz settings, not by this session'
  switch (m.status) {
    case 'ready':
      return 'Recording · ready'
    case 'failed':
      return `Recording · failed${m.error ? `: ${m.error}` : ''}`
    case 'processing':
      return 'Recording · processing'
    default:
      return 'Recording · waiting to be processed'
  }
}

function SessionGroupsDialog({
  session,
  onClose,
  onDone,
}: {
  session: LiveSessionRow
  onClose: () => void
  onDone: () => void
}) {
  const options = useQuery(
    () => liveApi.options(session.course.id),
    `live-options:${session.course.id}`,
  )
  const [picked, setPicked] = useState<number[]>(session.groups.map((g) => g.id))
  const [preview, setPreview] = useState<SessionGroupPreview | null>(null)
  const [changed, setChanged] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  // Linked groups to choose from, plus any kept from before that no longer include the course.
  const choices = [
    ...(options.data?.groups ?? []),
    ...session.groups
      .filter((g) => !g.linked)
      .map((g) => ({ id: g.id, name: `${g.name} (no longer linked)` })),
  ]

  async function go() {
    setBusy(true)
    setProblem(null)
    try {
      const answer = await liveApi.setGroups(session.id, picked, preview?.impact_token)
      if (answer.saved) return onDone()
      setPreview(answer.preview)
      setChanged(false)
    } catch (err) {
      const body = err instanceof ApiError ? (err.body as { preview?: SessionGroupPreview }) : null
      if (err instanceof ApiError && err.status === 409 && body?.preview) {
        setPreview(body.preview)
        setChanged(true)
      } else setProblem(err instanceof Error ? err.message : 'That didn’t save.')
    } finally {
      setBusy(false)
    }
  }

  const names = (rows: { name: string }[]) => rows.map((r) => r.name).join(', ')
  return (
    <Dialog
      title="Who sees this session"
      width={540}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="btn"
            onClick={preview ? () => setPreview(null) : onClose}
          >
            {preview ? 'Back' : 'Cancel'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void go()}
          >
            {busy ? 'Working…' : preview ? 'Confirm' : 'Review changes'}
          </button>
        </>
      }
    >
      {preview ? (
        <div className={page.stack}>
          {changed && (
            <p role="alert" className={page.note}>
              Something changed since you looked. Check this again before confirming.
            </p>
          )}
          {preview.gaining.length > 0 && <p>Will see it: {names(preview.gaining)}</p>}
          {preview.losing.length > 0 && (
            <p>
              Won’t see it any more: {names(preview.losing)}
              {preview.losing[0].recordings > 0 && ' (including its recordings)'}
            </p>
          )}
          {preview.kept_off.length > 0 && (
            <p>Stay switched off for them: {names(preview.kept_off)}</p>
          )}
          <p className={page.note}>
            {preview.unaffected_count}{' '}
            {preview.unaffected_count === 1 ? 'person isn’t' : 'people aren’t'} affected.
          </p>
        </div>
      ) : (
        <fieldset className={page.stack}>
          <legend className={page.note}>Tick none for everyone on the course.</legend>
          {choices.map((g) => (
            <label key={g.id}>
              <input
                type="checkbox"
                checked={picked.includes(g.id)}
                onChange={(e) =>
                  setPicked((x) => (e.target.checked ? [...x, g.id] : x.filter((y) => y !== g.id)))
                }
              />{' '}
              {g.name}
            </label>
          ))}
        </fieldset>
      )}
      {problem && (
        <p className={styles.problem} role="alert">
          {problem}
        </p>
      )}
    </Dialog>
  )
}
