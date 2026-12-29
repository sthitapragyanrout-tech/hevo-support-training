import { Fragment, useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import { adminApi, type EnrollmentPart, type EnrollmentRow } from './adminApi'
import { useImpact, workText } from './impact'
import { LessonChoices } from './LessonChoices'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  row: EnrollmentRow
  onClose: () => void
  onDone: (message: string) => void
}

type Choice = 'group' | 'on' | 'off'

const STATE_TEXT = {
  on: 'On',
  off: 'Off',
  held: 'On until their ticket ends',
} as const

/** Which modules and lessons of the course this learner gets: each follows their group, or is always on or
 * always off for them. Shows what changes before saving. */
export function ModulesDialog({ row, onClose, onDone }: Props) {
  const loaded = useQuery(() => adminApi.enrollmentModules(row.id), `modules:${row.id}`)
  const [picked, setPicked] = useState<Record<number, Choice>>({})
  const modules = loaded.data?.modules ?? []
  const lessons = modules.flatMap((m) => m.lessons ?? [])
  const choiceOf = (m: EnrollmentPart): Choice => picked[m.id] ?? (m.own ? m.own : 'group')
  const own = (parts: EnrollmentPart[]) => {
    const out: Record<number, 'on' | 'off'> = {}
    for (const p of parts) {
      const c = choiceOf(p)
      if (c !== 'group') out[p.id] = c
    }
    return out
  }
  const isOff = (p: EnrollmentPart) => {
    const c = choiceOf(p)
    return (c === 'group' ? (p.group_says ?? 'on') : c) === 'off'
  }
  const unchanged = [...modules, ...lessons].every((m) => choiceOf(m) === (m.own ?? 'group'))
  const impact = useImpact((token) =>
    adminApi.setOwnModules(row.id, own(modules), own(lessons), token),
  )
  const choose = (id: number) => (c: Choice) => setPicked((p) => ({ ...p, [id]: c }))

  async function confirm() {
    if (await impact.confirm())
      onDone(`${row.user.name}’s modules on ${row.course.title} are saved.`)
  }

  const reviewing = impact.preview !== null
  return (
    <Dialog
      title={`Modules for ${row.user.name}`}
      width={560}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={reviewing ? impact.back : onClose}>
            {reviewing ? 'Back' : 'Cancel'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={impact.busy || !loaded.data || unchanged}
            onClick={() => void (reviewing ? confirm() : impact.look())}
          >
            {impact.busy ? 'Working…' : reviewing ? 'Confirm' : 'Review changes'}
          </button>
        </>
      }
    >
      {loaded.loading ? (
        <PageState kind="loading" />
      ) : loaded.error || !loaded.data ? (
        <PageState kind="error" title="Couldn’t load the modules" onRetry={loaded.reload}>
          {loaded.error}
        </PageState>
      ) : reviewing && impact.preview ? (
        <div className={page.stack}>
          {impact.changed && (
            <p role="alert" className={page.note}>
              Something changed since you looked. Check this again before confirming.
            </p>
          )}
          <ul className={page.list}>
            {(impact.preview.modules ?? []).map((m) => (
              <li key={m.id}>
                <strong>{m.title}</strong>: {STATE_TEXT[m.before]} → {STATE_TEXT[m.after]}
                {m.own_after === null ? ' (follows the group)' : ''}
              </li>
            ))}
          </ul>
          {impact.preview.work_lost && (
            <p className={page.note}>
              Done in what they lose: {workText(impact.preview.work_lost)}. It is kept and comes
              back if they get it again.
            </p>
          )}
        </div>
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            On <strong>{row.course.title}</strong>
            {loaded.data.group ? (
              <>
                , in <strong>{loaded.data.group}</strong>
              </>
            ) : null}
            . A module or lesson follows the group unless you set it for them. One that is off is
            hidden and they can’t open it; what they did in it is kept.
          </p>
          <div className={page.moduleChoices} role="group" aria-label="Modules">
            {modules.map((m) => (
              <Fragment key={m.id}>
                <PartRow part={m} choice={choiceOf(m)} onChange={choose(m.id)} />
                <LessonChoices
                  module={m.title}
                  total={m.lessons?.length ?? 0}
                  off={(m.lessons ?? []).filter(isOff).length}
                >
                  {isOff(m) && (
                    <p className={page.note}>The module is off, so none of these are shown.</p>
                  )}
                  <div className={page.moduleChoices}>
                    {(m.lessons ?? []).map((l) => (
                      <PartRow key={l.id} part={l} choice={choiceOf(l)} onChange={choose(l.id)} />
                    ))}
                  </div>
                </LessonChoices>
              </Fragment>
            ))}
          </div>
        </div>
      )}
      {impact.problem && (
        <p className={styles.problem} role="alert">
          {impact.problem}
        </p>
      )}
    </Dialog>
  )
}

/** A module or a lesson: what the group says, and this learner's own setting. */
function PartRow({
  part: m,
  choice,
  onChange,
}: {
  part: EnrollmentPart
  choice: Choice
  onChange: (c: Choice) => void
}) {
  const group = m.group_says === 'off' ? 'Off' : 'On'
  return (
    <>
      <span>
        {m.title}
        {m.own && (
          <span className={page.muted}>
            {' '}
            · Own setting
            {(m.own === 'on') === (m.group_says !== 'off') ? ' (matches group)' : ''}
          </span>
        )}
        {m.state === 'held' && <span className={page.muted}> · On until their ticket ends</span>}
      </span>
      <span className={page.muted}>Group: {group}</span>
      <select
        className="input"
        aria-label={m.title}
        value={choice}
        onChange={(e) => onChange(e.target.value as Choice)}
      >
        <option value="group">Follow group</option>
        <option value="on">Always on</option>
        <option value="off">Always off</option>
      </select>
    </>
  )
}
