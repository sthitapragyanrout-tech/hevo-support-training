import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { adminApi, type EnrollOptions, type EnrollmentRow } from './adminApi'
import { useImpact } from './impact'
import { ImpactLists } from './ImpactPreview'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  row: EnrollmentRow
  groups: EnrollOptions['programs']
  onClose: () => void
  onDone: (message: string) => void
}

/** Which group (L1, L2, …) this enrollment is in. Only groups that include the course are
 * offered. A group can switch modules (and live sessions) on or off, so the change is shown
 * first; the learner's own module settings go with them. */
export function GroupDialog({ row, groups, onClose, onDone }: Props) {
  const [group, setGroup] = useState(row.program ? String(row.program.id) : '')
  const fitting = groups.filter((g) => g.course_ids.includes(row.course.id))
  const target = group ? Number(group) : null
  const impact = useImpact((token) => adminApi.changeGroup(row.id, target, token))
  const reviewing = impact.preview !== null
  const unchanged = (row.program?.id ?? null) === target

  async function confirm() {
    if (!(await impact.confirm())) return
    const name = fitting.find((g) => String(g.id) === group)?.name
    onDone(
      name
        ? `${row.user.name} is in ${name} for ${row.course.title}.`
        : `${row.user.name} is in no group for ${row.course.title}.`,
    )
  }

  return (
    <Dialog
      title={`Group for ${row.user.name}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={reviewing ? impact.back : onClose}>
            {reviewing ? 'Back' : 'Cancel'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={impact.busy || unchanged}
            onClick={() => void (reviewing ? confirm() : impact.look())}
          >
            {impact.busy ? 'Working…' : reviewing ? 'Confirm' : 'Review changes'}
          </button>
        </>
      }
    >
      {reviewing && impact.preview ? (
        <div className={page.stack}>
          {impact.changed && (
            <p role="alert" className={page.note}>
              Something changed since you looked. Check this again before confirming.
            </p>
          )}
          <p className={page.note}>
            From <strong>{impact.preview.from ?? 'no group'}</strong> to{' '}
            <strong>{impact.preview.to ?? 'no group'}</strong>.
          </p>
          <ImpactLists preview={impact.preview} />
          {(impact.preview.own_settings ?? []).length > 0 && (
            <section aria-label="Their own settings">
              <h3 className={page.subhead}>Their own module settings stay</h3>
              <ul className={page.list}>
                {(impact.preview.own_settings ?? []).map((o) => (
                  <li key={o.title}>
                    {o.title}: always {o.own}
                    {o.matches_new_group
                      ? ' (matches the new group)'
                      : ' (differs from the new group)'}
                  </li>
                ))}
              </ul>
            </section>
          )}
          <SessionChanges preview={impact.preview} />
        </div>
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            On <strong>{row.course.title}</strong>. The group decides which modules and live
            sessions they get (unless set for them), and how results are grouped.
          </p>
          <label className={styles.field}>
            <span>Group</span>
            <select
              className="input"
              aria-label="Group"
              value={group}
              onChange={(e) => setGroup(e.target.value)}
            >
              <option value="">No group</option>
              {fitting.map((g) => (
                <option key={g.id} value={g.id}>
                  {g.name}
                </option>
              ))}
            </select>
          </label>
          {fitting.length === 0 && (
            <p className={page.note}>
              No group includes this course yet. Add it to one under Groups.
            </p>
          )}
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

function SessionChanges({
  preview,
}: {
  preview: NonNullable<ReturnType<typeof useImpact>['preview']>
}) {
  const s = preview.sessions
  if (!s || s.gaining.length + s.losing.length + s.kept_off.length === 0) return null
  return (
    <section aria-label="Live sessions">
      <h3 className={page.subhead}>Live sessions</h3>
      <ul className={page.list}>
        {s.gaining.map((x) => (
          <li key={`g${x.id}`}>Will see {x.title}</li>
        ))}
        {s.losing.map((x) => (
          <li key={`l${x.id}`}>Won’t see {x.title}</li>
        ))}
        {s.kept_off.map((x) => (
          <li key={`k${x.id}`}>{x.title} stays switched off for them</li>
        ))}
      </ul>
    </section>
  )
}
