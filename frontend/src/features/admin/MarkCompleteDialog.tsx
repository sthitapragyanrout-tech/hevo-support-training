import { useEffect, useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import {
  adminApi,
  type EnrollmentRow,
  type MarkCompleteModule,
  type MarkCompletePerson,
} from './adminApi'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  rows: EnrollmentRow[]
  onClose: () => void
  onDone: (message: string) => void
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

const BLOCKED: Record<string, string> = {
  withdrawn: 'withdrawn',
  missing: 'their version doesn’t have this lesson',
  off: 'this module is switched off for them',
}

/** Mark one lesson complete for the ticked people (all on one course): its required videos and
 * readings, and the lesson, so the next lesson opens. Quizzes and other assessed work are left for
 * them. Shows what happens to each person first; nothing is saved unless everyone can be marked. */
export function MarkCompleteDialog({ rows, onClose, onDone }: Props) {
  const ids = rows.map((r) => r.id)
  const [modules, setModules] = useState<MarkCompleteModule[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lessonId, setLessonId] = useState<number | null>(null)
  const [people, setPeople] = useState<MarkCompletePerson[] | null>(null)
  const [checking, setChecking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    adminApi
      .markCompleteLessons(ids)
      .then((r) => live && setModules(r.modules))
      .catch((err) => live && setError(err instanceof Error ? err.message : 'Couldn’t load.'))
    return () => {
      live = false
    }
    // Looked at once, when the dialog opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function choose(id: number | null) {
    setLessonId(id)
    setPeople(null)
    setProblem(null)
    if (id === null) return
    setChecking(true)
    try {
      const r = await adminApi.markCompletePreview(ids, id)
      setPeople(r.people)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'Couldn’t check them.')
    } finally {
      setChecking(false)
    }
  }

  const toMark = people?.filter((p) => p.status === 'mark') ?? []
  const done = people?.filter((p) => p.status === 'done') ?? []
  const blocked = people?.filter((p) => p.status in BLOCKED) ?? []

  async function save() {
    if (lessonId === null) return
    setBusy(true)
    setProblem(null)
    try {
      const r = await adminApi.markComplete(ids, lessonId)
      onDone(
        `Marked the lesson complete for ${plural(r.marked, 'person', 'people')}.` +
          (r.skipped ? ` ${plural(r.skipped, 'person was', 'people were')} already complete.` : ''),
      )
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t mark it complete.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Mark a lesson complete for ${plural(rows.length, 'person', 'people')}`}
      width={600}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || checking || toMark.length === 0 || blocked.length > 0}
            onClick={() => void save()}
          >
            {busy ? 'Marking…' : `Mark complete for ${plural(toMark.length, 'person', 'people')}`}
          </button>
        </>
      }
    >
      {error ? (
        <PageState kind="error" title="Couldn’t load the lessons">
          {error}
        </PageState>
      ) : !modules ? (
        <PageState kind="loading" />
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            Marks the lesson’s required videos and readings complete and opens the next lesson.
            Quizzes and other assessed work are left for them to do; until they are done, the lesson
            isn’t counted as complete. Their record shows it was marked by you.
          </p>
          <label className={styles.field}>
            <span>Lesson</span>
            {/* A list that scrolls inside the dialog: a long course made the dropdown cover the
                whole screen. */}
            <select
              className={`input ${page.lessonList}`}
              size={10}
              value={lessonId === null ? '' : String(lessonId)}
              onChange={(e) => void choose(e.target.value ? Number(e.target.value) : null)}
            >
              {/* Nothing chosen yet: without this, the first lesson would show as picked. */}
              <option value="" hidden />
              {modules.map((m) => (
                <optgroup key={m.id} label={m.title}>
                  {m.lessons.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.title}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
          {checking && <PageState kind="loading" />}
          {people && (
            <>
              {toMark.length > 0 && (
                <ul className={page.menu} aria-label="Will be marked complete">
                  {toMark.map((p) => (
                    <li key={p.enrollment_id} className={page.note}>
                      <strong>{p.name}</strong>
                      {p.to_mark.length > 0 && <> · marks {p.to_mark.join(', ')}</>}
                      {p.left.length > 0 && (
                        <span className={page.muted}> · still to do: {p.left.join(', ')}</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {done.length > 0 && (
                <p className={page.muted}>Already complete: {done.map((p) => p.name).join(', ')}</p>
              )}
              {blocked.length > 0 && (
                <div role="alert">
                  <p className={page.note}>
                    <strong>Untick these people to go ahead:</strong>
                  </p>
                  <ul className={page.menu} aria-label="Can’t be marked">
                    {blocked.map((p) => (
                      <li key={p.enrollment_id} className={page.muted}>
                        <strong>{p.name}</strong> · {BLOCKED[p.status]}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {toMark.length === 0 && blocked.length === 0 && (
                <p className={page.note}>Everyone ticked has already completed this lesson.</p>
              )}
            </>
          )}
          {problem && (
            <p className={styles.problem} role="alert">
              {problem}
            </p>
          )}
        </div>
      )}
    </Dialog>
  )
}
