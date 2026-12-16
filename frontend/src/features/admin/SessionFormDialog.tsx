import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import {
  liveApi,
  toLocalInput,
  withOffset,
  type LiveSessionRow,
  type SessionFields,
} from './liveApi'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  /** Editing this one; without it, a new session. */
  session?: LiveSessionRow
  /** A new session on this course (from the course's own page). */
  courseId?: number
  onClose: () => void
  onDone: (session: LiveSessionRow) => void
}

/** Schedule a live session, or change its details. Groups are set here only when creating; an
 * existing session's groups change through their own dialog, which shows who is affected. */
export function SessionFormDialog({ session, courseId: forCourse, onClose, onDone }: Props) {
  const editing = session !== undefined
  const [courseId, setCourseId] = useState<number | null>(session?.course.id ?? forCourse ?? null)
  const options = useQuery(() => liveApi.options(courseId ?? undefined), `live-options:${courseId}`)
  const [title, setTitle] = useState(session?.title ?? '')
  const [starts, setStarts] = useState(session ? toLocalInput(session.starts_at) : '')
  const [ends, setEnds] = useState(session ? toLocalInput(session.ends_at) : '')
  const [moduleId, setModuleId] = useState<string>(session?.module ? String(session.module.id) : '')
  const [joinUrl, setJoinUrl] = useState(session?.join_url ?? '')
  const [groups, setGroups] = useState<number[]>([])
  const [trainer, setTrainer] = useState<string>(
    session?.trainer?.id ? String(session.trainer.id) : session?.trainer ? 'guest' : '',
  )
  const [guest, setGuest] = useState(
    session?.trainer && !session.trainer.id ? session.trainer.name : '',
  )
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const data = options.data
  const isAdmin = data?.is_admin ?? false

  async function save() {
    setBusy(true)
    setProblem(null)
    const body: Partial<SessionFields> = {
      title,
      starts_at: starts ? withOffset(starts) : '',
      ends_at: ends ? withOffset(ends) : '',
      module_id: moduleId ? Number(moduleId) : null,
      join_url: joinUrl,
    }
    if (isAdmin && (trainer !== '' || editing)) {
      if (trainer === 'guest') {
        body.trainer_id = null
        body.trainer_name = guest
      } else if (trainer) body.trainer_id = Number(trainer)
    }
    try {
      const saved = editing
        ? await liveApi.update(session.id, body)
        : await liveApi.create({
            ...(body as SessionFields),
            course_id: courseId ?? undefined,
            group_ids: groups,
          })
      onDone(saved)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t save the session.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={editing ? 'Edit session' : 'New live session'}
      width={560}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !courseId || !title.trim() || !starts || !ends}
            onClick={() => void save()}
          >
            {busy ? 'Saving…' : editing ? 'Save' : 'Create session'}
          </button>
        </>
      }
    >
      <div className={page.stack}>
        {!editing && (
          <label className={styles.field}>
            <span>Course</span>
            <select
              className="input"
              aria-label="Course"
              value={courseId ?? ''}
              onChange={(e) => {
                setCourseId(e.target.value ? Number(e.target.value) : null)
                setModuleId('')
                setGroups([])
              }}
            >
              <option value="">Choose a course</option>
              {(data?.courses ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.title}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className={styles.field}>
          <span>Title</span>
          <input
            className="input"
            aria-label="Title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </label>
        <div className={page.dates}>
          <label className={styles.field}>
            <span>Starts</span>
            <input
              className="input"
              type="datetime-local"
              aria-label="Starts"
              value={starts}
              onChange={(e) => setStarts(e.target.value)}
            />
          </label>
          <label className={styles.field}>
            <span>Ends</span>
            <input
              className="input"
              type="datetime-local"
              aria-label="Ends"
              value={ends}
              onChange={(e) => setEnds(e.target.value)}
            />
          </label>
        </div>
        <label className={styles.field}>
          <span>Module (where it shows on the course page)</span>
          <select
            className="input"
            aria-label="Module"
            value={moduleId}
            disabled={!courseId}
            onChange={(e) => setModuleId(e.target.value)}
          >
            <option value="">By its date</option>
            {(data?.modules ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {m.title}
              </option>
            ))}
          </select>
        </label>
        <label className={styles.field}>
          <span>Join link</span>
          <input
            className="input"
            aria-label="Join link"
            placeholder="https://"
            value={joinUrl}
            onChange={(e) => setJoinUrl(e.target.value)}
          />
        </label>
        {isAdmin && (
          <label className={styles.field}>
            <span>Trainer</span>
            <select
              className="input"
              aria-label="Trainer"
              value={trainer}
              onChange={(e) => setTrainer(e.target.value)}
            >
              <option value="">{editing ? 'No one' : 'Me'}</option>
              {(data?.trainers ?? []).map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
              <option value="guest">A guest (no account)</option>
            </select>
          </label>
        )}
        {isAdmin && trainer === 'guest' && (
          <label className={styles.field}>
            <span>Guest’s name</span>
            <input
              className="input"
              aria-label="Guest’s name"
              value={guest}
              onChange={(e) => setGuest(e.target.value)}
            />
          </label>
        )}
        {!editing && courseId && (
          <fieldset className={page.stack}>
            <legend>Who sees it</legend>
            {(data?.groups ?? []).length === 0 ? (
              <p className={page.note}>
                No group includes this course: everyone on it will see it.
              </p>
            ) : (
              <>
                <p className={page.note}>Tick none for everyone on the course.</p>
                {(data?.groups ?? []).map((g) => (
                  <label key={g.id}>
                    <input
                      type="checkbox"
                      checked={groups.includes(g.id)}
                      onChange={(e) =>
                        setGroups((x) =>
                          e.target.checked ? [...x, g.id] : x.filter((y) => y !== g.id),
                        )
                      }
                    />{' '}
                    {g.name}
                  </label>
                ))}
              </>
            )}
          </fieldset>
        )}
        {problem && (
          <p className={styles.problem} role="alert">
            {problem}
          </p>
        )}
      </div>
    </Dialog>
  )
}
