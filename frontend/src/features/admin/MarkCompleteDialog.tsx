import { useEffect, useRef, useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import {
  adminApi,
  type EnrollmentRow,
  type MarkCompleteLesson,
  type MarkCompleteModule,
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
  off: 'this lesson or its module is switched off for them',
}

/** Mark one or more lessons complete for the ticked people (all on one course): each lesson's
 * required videos and readings, and the lesson, so the next one opens. Quizzes and other assessed
 * work are left for them. Shows what happens to each person, lesson by lesson, first; nothing is
 * saved unless everyone can be marked on every lesson. */
export function MarkCompleteDialog({ rows, onClose, onDone }: Props) {
  const ids = rows.map((r) => r.id)
  const [modules, setModules] = useState<MarkCompleteModule[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<number[]>([])
  const [lessons, setLessons] = useState<MarkCompleteLesson[] | null>(null)
  const [checking, setChecking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  // Ticking quickly sends several checks: only the latest one's answer is shown.
  const latest = useRef(0)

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

  async function toggle(id: number) {
    const next = picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id]
    setPicked(next)
    setLessons(null)
    setProblem(null)
    const ask = ++latest.current
    if (next.length === 0) {
      setChecking(false)
      return
    }
    setChecking(true)
    try {
      const r = await adminApi.markCompletePreview(ids, next)
      if (ask === latest.current) setLessons(r.lessons)
    } catch (err) {
      if (ask === latest.current)
        setProblem(err instanceof Error ? err.message : 'Couldn’t check them.')
    } finally {
      if (ask === latest.current) setChecking(false)
    }
  }

  const all = lessons ?? []
  const anyToMark = all.some((l) => l.people.some((p) => p.status === 'mark'))
  const anyBlocked = all.some((l) => l.people.some((p) => p.status in BLOCKED))
  const markCount = all.filter((l) => l.people.some((p) => p.status === 'mark')).length

  async function save() {
    if (picked.length === 0) return
    setBusy(true)
    setProblem(null)
    try {
      const r = await adminApi.markComplete(ids, picked)
      onDone(
        `Marked ${plural(r.lessons, 'lesson')} complete for ${plural(r.marked, 'person', 'people')}.` +
          (r.skipped ? ` ${plural(r.skipped, 'person was', 'people were')} already complete.` : ''),
      )
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t mark them complete.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Mark lessons complete for ${plural(rows.length, 'person', 'people')}`}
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
            disabled={busy || checking || !anyToMark || anyBlocked}
            onClick={() => void save()}
          >
            {busy
              ? 'Marking…'
              : `Mark ${markCount > 0 ? plural(markCount, 'lesson') : 'lessons'} complete`}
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
            Marks each lesson’s required videos and readings complete and opens the next lesson.
            Quizzes and other assessed work are left for them to do; until they are done, the lesson
            isn’t counted as complete. Their record shows it was marked by you.
          </p>
          {/* Tick boxes in a box that scrolls inside the dialog, grouped by module. */}
          <fieldset className={page.lessonList}>
            <legend className={page.note}>
              Lessons{picked.length > 0 && ` · ${picked.length} ticked`}
            </legend>
            {modules.map((m) => (
              <div key={m.id} role="group" aria-label={m.title}>
                <p className={page.lessonModule}>{m.title}</p>
                {m.lessons.map((l) => (
                  <label key={l.id} className={styles.inline}>
                    <input
                      type="checkbox"
                      checked={picked.includes(l.id)}
                      onChange={() => void toggle(l.id)}
                    />
                    {l.title}
                  </label>
                ))}
              </div>
            ))}
          </fieldset>
          {checking && <PageState kind="loading" />}
          {all.map(({ lesson, people }) => {
            const toMark = people.filter((p) => p.status === 'mark')
            const done = people.filter((p) => p.status === 'done')
            const blocked = people.filter((p) => p.status in BLOCKED)
            return (
              <section key={lesson.id} aria-label={lesson.title} className={page.stack}>
                <p className={page.note}>
                  <strong>{lesson.title}</strong>
                </p>
                {toMark.length > 0 && (
                  <ul className={page.menu} aria-label={`Will be marked complete: ${lesson.title}`}>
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
                {done.length > 0 && (toMark.length > 0 || blocked.length > 0) && (
                  <p className={page.muted}>
                    Already complete: {done.map((p) => p.name).join(', ')}
                  </p>
                )}
                {blocked.length > 0 && (
                  <div role="alert">
                    <p className={page.note}>
                      <strong>Untick these people to go ahead:</strong>
                    </p>
                    <ul className={page.menu} aria-label={`Can’t be marked: ${lesson.title}`}>
                      {blocked.map((p) => (
                        <li key={p.enrollment_id} className={page.muted}>
                          <strong>{p.name}</strong> · {BLOCKED[p.status]}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {toMark.length === 0 && blocked.length === 0 && (
                  <p className={page.muted}>Everyone ticked has already completed it.</p>
                )}
              </section>
            )
          })}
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
