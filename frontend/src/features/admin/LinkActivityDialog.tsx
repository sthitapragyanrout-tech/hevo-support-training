import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { formatWhen } from '../catalog/activities/quizSchedule'
import { liveApi, type LinkableActivity, type LiveSessionRow } from './liveApi'
import { useQuery } from './useQuery'
import styles from './LinkActivityDialog.module.css'
import people from './people.module.css'

const TYPE = { mcq: 'Quiz', manual_sim: 'Mentor-rated' } as const

/** What already decides when learners can take it: a hide, Studio times. */
function timingFacts(a: LinkableActivity): string[] {
  const facts: string[] = []
  if (a.hidden === 'manual') facts.push('Hidden until you show it')
  if (a.hidden === 'until_open') facts.push('Hidden until it opens')
  if (a.timing?.opens_at) facts.push(`Opens ${formatWhen(Date.parse(a.timing.opens_at))}`)
  if (a.timing?.closes_at) facts.push(`Closes ${formatWhen(Date.parse(a.timing.closes_at))}`)
  return facts
}

/** Link one of the course's quizzes or mentor-rated activities under After. The link only
 * points to it: when learners can take it is decided where it always was. */
export function LinkActivityDialog({
  session,
  onClose,
  onAdd,
}: {
  session: LiveSessionRow
  onClose: () => void
  onAdd: (body: { title: string; activity: number }) => void
}) {
  const options = useQuery(() => liveApi.linkable(session.id), `live-linkable:${session.id}`)
  const [picked, setPicked] = useState<number | null>(null)
  const [title, setTitle] = useState('')
  const all = options.data?.activities ?? []
  const choice = all.find((a) => a.id === picked) ?? null
  const modules = [...new Set(all.map((a) => a.module))]

  return (
    <Dialog
      title="Add a quiz or activity"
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
            disabled={!choice || choice.linked}
            onClick={() =>
              choice && onAdd({ title: title.trim() || choice.title, activity: choice.id })
            }
          >
            Add under After
          </button>
        </>
      }
    >
      {options.loading && <p className={people.sub}>Loading…</p>}
      {options.error && <p className={people.problem}>{options.error}</p>}
      {options.data && options.data.version === null && (
        <p className={people.sub}>This course has no published version yet.</p>
      )}
      {options.data && options.data.version !== null && all.length === 0 && (
        <p className={people.sub}>This course has no quizzes or mentor-rated activities.</p>
      )}
      {all.length > 0 && (
        <div className={people.form}>
          <label className={people.field}>
            <span>Quiz or activity</span>
            <select
              className="input"
              value={picked ?? ''}
              onChange={(e) => {
                setPicked(e.target.value ? Number(e.target.value) : null)
                setTitle('')
              }}
            >
              <option value="">Choose…</option>
              {modules.map((m) => (
                <optgroup key={m} label={m}>
                  {all
                    .filter((a) => a.module === m)
                    .map((a) => (
                      <option key={a.id} value={a.id} disabled={a.linked}>
                        {a.lesson} · {a.title} ({TYPE[a.type]}){a.linked ? ' · already added' : ''}
                      </option>
                    ))}
                </optgroup>
              ))}
            </select>
          </label>
          {choice && (
            <>
              <label className={people.field}>
                <span>Title learners see</span>
                <input
                  className="input"
                  value={title}
                  placeholder={choice.title}
                  maxLength={200}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              {choice.type === 'mcq' ? (
                <div className={styles.note} role="note">
                  <p>
                    Adding this quiz to After does not schedule it. Learners may be able to take it
                    before the session if its lesson and quiz settings allow.
                  </p>
                  {timingFacts(choice).length > 0 ? (
                    <p className={styles.facts}>Now: {timingFacts(choice).join(' · ')}</p>
                  ) : (
                    <p className={styles.facts}>
                      Now: no times or hide set, so it opens with its lesson.
                    </p>
                  )}
                </div>
              ) : (
                <div className={styles.note} role="note">
                  <p>
                    Learners still hand in their work in the activity, and a mentor rates it, as
                    always. Adding it here doesn’t change when it opens.
                  </p>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </Dialog>
  )
}
