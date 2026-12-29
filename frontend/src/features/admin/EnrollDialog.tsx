import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { adminApi, type EnrollOptions, type EnrollResult, type Person } from './adminApi'
import { hasTarget, targetBody, type Target } from './targetModel'
import { EnrollTarget } from './EnrollTarget'
import { everything, ModuleChecklist, moduleBody, type ModulePick } from './ModuleChecklist'
import { StartDateField } from './StartDateField'
import { useDebounced, useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  options: EnrollOptions
  onClose: () => void
  onDone: (message: string) => void
  /** Adding people to this group (from the Groups page): the target is fixed to it. */
  group?: { id: number; name: string }
}

const OUTCOME: Record<string, string> = {
  enrolled: 'Enrolled',
  reactivated: 'Enrolled again',
  already: 'Already enrolled',
}

/** Pick people, pick a course or program (and a mentor), enrol them. */
export function EnrollDialog({ options, onClose, onDone, group }: Props) {
  const [target, setTarget] = useState<Target>(
    group ? { kind: 'program', id: String(group.id) } : { kind: 'course', id: '' },
  )
  const [mentor, setMentor] = useState('')
  const [startsOn, setStartsOn] = useState('')
  const [search, setSearch] = useState('')
  // null = everything (the default); otherwise the modules and lessons chosen.
  const [picked, setPicked] = useState<ModulePick | null>(null)
  const [chosen, setChosen] = useState<Person[]>([])
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [results, setResults] = useState<EnrollResult[] | null>(null)
  const term = useDebounced(search)

  const courseId = target.kind === 'course' && target.id ? Number(target.id) : undefined
  const found = useQuery(
    () => adminApi.enrollPeople({ search: term, course: courseId }),
    `people:${term}:${courseId ?? ''}`,
  )
  const ids = new Set(chosen.map((p) => p.id))
  const modules = courseId ? (options.courses.find((c) => c.id === courseId)?.modules ?? []) : []
  const pick = picked ?? everything(modules)

  function toggle(person: Person) {
    setChosen((list) =>
      list.some((p) => p.id === person.id)
        ? list.filter((p) => p.id !== person.id)
        : [...list, person],
    )
  }

  async function submit() {
    setBusy(true)
    setProblem(null)
    try {
      const reply = await adminApi.enroll({
        user_ids: chosen.map((p) => p.id),
        ...targetBody(target),
        mentor_id: mentor ? Number(mentor) : null,
        ...(startsOn ? { starts_on: startsOn } : {}),
        ...(target.kind === 'course' ? moduleBody(modules, pick) : {}),
      })
      setResults(reply.results)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t enroll them.')
    } finally {
      setBusy(false)
    }
  }

  if (results) {
    const failed = results.filter((r) => r.outcome === 'failed')
    // Adding to a group counts only people who are now in it and weren't before.
    const fresh = results.filter((r) =>
      group
        ? (r.courses ?? []).some(
            (c) => c.outcome === 'enrolled' || c.outcome === 'reactivated' || c.group === 'joined',
          )
        : r.outcome === 'enrolled' || r.outcome === 'reactivated' || r.outcome === 'program',
    )
    const doneText = group
      ? fresh.length === 0
        ? `No one new was added to ${group.name}.`
        : `Added ${fresh.length} ${fresh.length === 1 ? 'person' : 'people'} to ${group.name}.`
      : `Enrolled ${fresh.length} ${fresh.length === 1 ? 'person' : 'people'}.`
    return (
      <Dialog
        title="Enrollment finished"
        onClose={() => onDone(doneText)}
        actions={
          <button type="button" className="btn btn-primary" onClick={() => onDone(doneText)}>
            Done
          </button>
        }
      >
        <ul className={page.summary}>
          {results.map((r) => (
            <li key={r.user.id} className={r.outcome === 'failed' ? page.bad : undefined}>
              <strong>{r.user.name}</strong>:{' '}
              {r.outcome === 'failed'
                ? r.detail
                : r.outcome === 'program'
                  ? (r.courses ?? [])
                      .map(
                        (c) =>
                          c.detail ||
                          (c.group === 'joined'
                            ? 'Already enrolled; now in the group'
                            : c.group === 'same'
                              ? 'Already in the group'
                              : OUTCOME[c.outcome]),
                      )
                      .filter((v, i, all) => all.indexOf(v) === i)
                      .join('; ')
                  : OUTCOME[r.outcome]}
            </li>
          ))}
        </ul>
        {failed.length > 0 && (
          <p className={page.muted}>Those who couldn’t be enrolled are listed above.</p>
        )}
      </Dialog>
    )
  }

  return (
    <Dialog
      title={group ? `Add people to ${group.name}` : 'Enroll people'}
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
            disabled={
              busy ||
              chosen.length === 0 ||
              !hasTarget(target) ||
              (modules.length > 0 && pick.ticked.length === 0)
            }
            onClick={() => void submit()}
          >
            {busy
              ? 'Enrolling…'
              : `${group ? 'Add' : 'Enroll'} ${chosen.length || ''} ${chosen.length === 1 ? 'person' : 'people'}`.replace(
                  '  ',
                  ' ',
                )}
          </button>
        </>
      }
    >
      <div className={page.stack}>
        {group && (
          <p className={page.note}>
            They are enrolled on this group’s courses and put in {group.name}. Anyone already on one
            of those courses in no group joins it; anyone in another group stays there (move them
            with the group icon on Enrollments).
          </p>
        )}
        <EnrollTarget
          options={options}
          target={target}
          onTarget={(t) => {
            setTarget(t)
            setPicked(null)
          }}
          mentor={mentor}
          onMentor={setMentor}
          fixed={group !== undefined}
        />
        <ModuleChecklist modules={modules} pick={pick} onChange={setPicked} />
        <StartDateField value={startsOn} onChange={setStartsOn} />
        <div className={page.stack}>
          <label className={styles.field}>
            <span>Find people</span>
            <input
              type="search"
              className="input"
              placeholder="Name, email or employee id"
              aria-label="Find people"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          {chosen.length > 0 && (
            <ul className={page.chips} aria-label="Chosen people">
              {chosen.map((p) => (
                <li key={p.id} className={page.chip}>
                  {p.name}
                  <button type="button" aria-label={`Remove ${p.name}`} onClick={() => toggle(p)}>
                    ×
                  </button>
                </li>
              ))}
            </ul>
          )}
          {found.data && (
            <ul className={page.people} aria-label="People found">
              {found.data.results.length === 0 && (
                <li>
                  <span className={page.muted} style={{ padding: 'var(--sp-3)', display: 'block' }}>
                    No learners match. Add them first under People → Users.
                  </span>
                </li>
              )}
              {found.data.results.map((p) => (
                <li key={p.id}>
                  <label aria-disabled={p.on_course || undefined}>
                    <input
                      type="checkbox"
                      checked={ids.has(p.id)}
                      disabled={p.on_course}
                      onChange={() => toggle(p)}
                    />
                    <span className={styles.person}>
                      <strong>{p.name}</strong>
                      <span className={styles.sub}>
                        {p.name !== p.email ? p.email : ''}
                        {p.on_course
                          ? `${p.name !== p.email ? ' · ' : ''}Already on this course`
                          : ''}
                      </span>
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          )}
        </div>
        {problem && (
          <p className={styles.problem} role="alert">
            {problem}
          </p>
        )}
      </div>
    </Dialog>
  )
}
