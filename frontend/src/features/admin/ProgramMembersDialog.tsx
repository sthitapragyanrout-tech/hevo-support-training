import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import { adminApi, type ProgramRow } from './adminApi'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  program: ProgramRow
  onClose: () => void
  onDone: (message: string) => void
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** Who counts under a group, with a way to take people out: just out of the group (they stay
 * enrolled), or out and withdrawn from the courses they are on through it. */
export function ProgramMembersDialog({ program, onClose, onDone }: Props) {
  const members = useQuery(() => adminApi.programMembers(program.id), `members:${program.id}`)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const [withdraw, setWithdraw] = useState(false)
  const [term, setTerm] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const all = members.data?.results ?? []
  const needle = term.trim().toLowerCase()
  const list = needle
    ? all.filter((m) => `${m.name} ${m.email}`.toLowerCase().includes(needle))
    : all

  const toggle = (id: number) =>
    setPicked((now) => {
      const next = new Set(now)
      if (!next.delete(id)) next.add(id)
      return next
    })

  async function remove() {
    setBusy(true)
    setProblem(null)
    try {
      const r = await adminApi.removeProgramMembers(program.id, [...picked], withdraw)
      onDone(
        withdraw
          ? `Removed ${plural(r.people, 'person', 'people')} from ${program.name} and withdrew them from ${plural(r.withdrawn, 'course enrollment')}.`
          : `Removed ${plural(r.people, 'person', 'people')} from ${program.name}. Their enrollments are unchanged.`,
      )
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t remove them.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`People in ${program.name}`}
      width={560}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Close
          </button>
          <button
            type="button"
            className={`btn ${withdraw ? 'btn-danger' : 'btn-primary'}`}
            disabled={busy || picked.size === 0}
            onClick={() => void remove()}
          >
            {busy
              ? 'Working…'
              : withdraw
                ? `Remove and withdraw ${picked.size}`
                : `Remove ${picked.size}`}
          </button>
        </>
      }
    >
      {members.loading ? (
        <PageState kind="loading" />
      ) : members.error ? (
        <PageState kind="error" title="Couldn’t load the people" onRetry={members.reload}>
          {members.error}
        </PageState>
      ) : all.length === 0 ? (
        <p className={page.note}>
          No one is in this group now. Add people with Add people on the Groups list, or delete the
          group there.
        </p>
      ) : (
        <div className={page.stack}>
          <input
            className="input"
            type="search"
            aria-label="Find a person"
            placeholder="Find a person"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          <label className={styles.inline}>
            <input
              type="checkbox"
              checked={list.length > 0 && list.every((m) => picked.has(m.id))}
              onChange={() =>
                setPicked((now) => {
                  const next = new Set(now)
                  const every = list.every((m) => next.has(m.id))
                  list.forEach((m) => (every ? next.delete(m.id) : next.add(m.id)))
                  return next
                })
              }
            />
            Select all{needle ? ' shown' : ''} · {picked.size} selected
          </label>
          <ul className={`${page.menu} ${page.scrollList}`} aria-label="People in this group">
            {list.map((m) => (
              <li key={m.id}>
                <label className={styles.inline}>
                  <input
                    type="checkbox"
                    checked={picked.has(m.id)}
                    onChange={() => toggle(m.id)}
                    aria-label={`Select ${m.name}`}
                  />
                  <span className={styles.person}>
                    <strong>{m.name}</strong>
                    <span className={styles.sub}>
                      {m.name !== m.email && `${m.email} · `}
                      {m.courses.map((c) => c.title).join(', ')}
                    </span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <fieldset className={page.stack}>
            <legend className={page.note}>When removing</legend>
            <label className={styles.inline}>
              <input type="radio" checked={!withdraw} onChange={() => setWithdraw(false)} />
              Take them out of the group only. They stay enrolled and keep their progress.
            </label>
            <label className={styles.inline}>
              <input type="radio" checked={withdraw} onChange={() => setWithdraw(true)} />
              Also withdraw them from this group’s courses. Their progress is kept; they stop seeing
              the courses.
            </label>
          </fieldset>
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
