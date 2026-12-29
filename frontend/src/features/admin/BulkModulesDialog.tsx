import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { PageState } from '../../components/PageState'
import {
  adminApi,
  type BulkModuleState,
  type BulkModulesPreview,
  type EnrollmentRow,
} from './adminApi'
import { plural, useImpactFor, workText } from './impact'
import { LessonChoices } from './LessonChoices'
import { useQuery } from './useQuery'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  rows: EnrollmentRow[]
  onClose: () => void
  onDone: (message: string) => void
}

type Choice = 'keep' | 'on' | 'off'

const PRECEDENCE =
  'These changes create individual settings for the selected learners. They take precedence over group settings, now and later.'

/** Enable or disable modules and lessons for the ticked learners on one course: each change writes the same
 * Always on / Always off setting as the one-person dialog, only for the ones changed. Shows
 * what changes, person by person, before saving; all or nothing. */
export function BulkModulesDialog({ rows, onClose, onDone }: Props) {
  const ids = rows.map((r) => r.id)
  const loaded = useQuery(() => adminApi.bulkModuleStates(ids), `bulk-modules:${ids.join(',')}`)
  const [picked, setPicked] = useState<Record<number, Choice>>({})
  const changes: Record<number, 'on' | 'off'> = {}
  for (const [id, c] of Object.entries(picked)) if (c !== 'keep') changes[Number(id)] = c
  const impact = useImpactFor<BulkModulesPreview>((token) =>
    adminApi.setBulkModules(ids, changes, token),
  )
  const people = plural(rows.length, 'person', 'people')
  const preview = impact.preview
  const choose = (id: number) => (c: Choice) => setPicked((p) => ({ ...p, [id]: c }))
  const blocked = (preview?.blocked.length ?? 0) > 0

  async function confirm() {
    if (await impact.confirm())
      onDone(`Module settings saved for ${people} on ${loaded.data?.course.title}.`)
  }

  return (
    <Dialog
      title={`Modules for ${people}`}
      width={640}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={preview ? impact.back : onClose}>
            {preview ? 'Back' : 'Cancel'}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={
              impact.busy ||
              !loaded.data ||
              Object.keys(changes).length === 0 ||
              (preview !== null && blocked)
            }
            onClick={() => void (preview ? confirm() : impact.look())}
          >
            {impact.busy ? 'Working…' : preview ? 'Confirm' : 'Review changes'}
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
      ) : preview ? (
        <Review preview={preview} changed={impact.changed} />
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            On <strong>{loaded.data.course.title}</strong>. Leave a module or lesson on{' '}
            <em>No change</em> to keep everyone’s setting for it exactly as it is.
          </p>
          <p className={page.note}>
            <strong>{PRECEDENCE}</strong> To put someone back on their group’s setting, use Manage →
            Modules → Follow group for that person.
          </p>
          <ul className={page.accessList} aria-label="Modules">
            {loaded.data.modules.map((m) => {
              const lessons = m.lessons ?? []
              return (
                <li key={m.id}>
                  <PartRow part={m} choice={picked[m.id] ?? 'keep'} onChange={choose(m.id)} />
                  <LessonChoices
                    module={m.title}
                    total={lessons.length}
                    off={lessons.filter((l) => l.status === 'disabled').length}
                    open={lessons.some((l) => l.status === 'disabled' || l.status === 'mixed')}
                  >
                    <div className={page.accessLessons}>
                      {lessons.map((l) => (
                        <PartRow
                          key={l.id}
                          part={l}
                          what="lesson"
                          choice={picked[l.id] ?? 'keep'}
                          onChange={choose(l.id)}
                        />
                      ))}
                    </div>
                  </LessonChoices>
                </li>
              )
            })}
          </ul>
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

function statusText(m: BulkModuleState): string {
  const present = m.on + m.held + m.off
  if (m.status === 'missing') return 'Not in their version'
  if (m.status === 'enabled') return `On for all ${present}`
  if (m.status === 'disabled') return `Off for all ${present}`
  return `Mixed: on for ${m.on + m.held}, off for ${m.off}`
}

/** A module or a lesson: how they stand on it, and what to do. */
function PartRow({
  part: m,
  what = 'module',
  choice,
  onChange,
}: {
  part: BulkModuleState
  what?: 'module' | 'lesson'
  choice: Choice
  onChange: (c: Choice) => void
}) {
  const notes: string[] = []
  if (m.held) notes.push(`${m.held} on until their ticket ends`)
  if (m.own_on) notes.push(`${m.own_on} with their own Always on`)
  if (m.own_off) notes.push(`${m.own_off} with their own Always off`)
  for (const g of m.group_off) notes.push(`Group ${g.group} says off (${g.people})`)
  const missing = m.missing_in.map(
    (v) => `Not in v${v.version} for ${plural(v.people, 'person', 'people')}`,
  )
  return (
    <div className={page.accessRow}>
      <span>
        {m.title}
        <span className={page.accessMeta}>
          <span>{statusText(m)}</span>
          {notes.length > 0 && ` · ${notes.join(' · ')}`}
          {missing.length > 0 && <span className={page.older}> · {missing.join(' · ')}</span>}
        </span>
      </span>
      <select
        className="input"
        aria-label={m.title}
        value={choice}
        disabled={m.missing > 0}
        title={m.missing > 0 ? `Not every selected learner’s version has this ${what}` : undefined}
        onChange={(e) => onChange(e.target.value as Choice)}
      >
        <option value="keep">No change</option>
        <option value="on">Enable for all selected</option>
        <option value="off">Disable for all selected</option>
      </select>
    </div>
  )
}

function Review({ preview, changed }: { preview: BulkModulesPreview; changed: boolean }) {
  const n = (k: number) => plural(k, 'person', 'people')
  return (
    <div className={page.stack}>
      {changed && (
        <p role="alert" className={page.note}>
          Something changed since you looked. Check this again before confirming.
        </p>
      )}
      {preview.blocked.length > 0 && (
        <div role="alert">
          <p className={styles.problem}>
            Can’t apply: {n(preview.blocked.length)} {preview.blocked.length === 1 ? 'has' : 'have'}{' '}
            a practice ticket open in something you are switching off. Nothing will be changed.
          </p>
          <ul className={page.list}>
            {preview.blocked.map((b) => (
              <li key={b.enrollment_id}>
                {b.name}: {b.modules.join(', ')}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ul className={page.list}>
        {preview.modules.map((m) => (
          <li key={m.id}>
            {m.action === 'on' ? (
              <>
                <strong>Enable {m.title}</strong> for {n(m.gaining + m.already)}: {m.gaining} gain
                it
                {m.already > 0 && `; ${m.already} already have it and get an Always on setting`}.
              </>
            ) : (
              <>
                <strong>Disable {m.title}</strong> for {n(m.losing + m.already)}: {m.losing} lose it
                {m.with_work.length > 0 && ` (${m.with_work.length} with work, listed below)`}
                {m.already > 0 && `; ${m.already} already off`}.
              </>
            )}
            {m.replacing_own > 0 &&
              ` ${n(m.replacing_own)} had their own Always ${m.action === 'on' ? 'off' : 'on'}; it becomes Always ${m.action}.`}
            {m.action === 'on' &&
              m.held > 0 &&
              ` ${n(m.held)} had it only until their practice ticket ends; now they keep it.`}
            {m.action === 'on' &&
              (m.module_off ?? 0) > 0 &&
              ` ${n(m.module_off ?? 0)} won’t see it yet: its module is off for them.`}
            {m.action === 'off' && m.with_work.length > 0 && (
              <ul className={page.list}>
                {m.with_work.map((p) => (
                  <li key={p.enrollment_id}>
                    {p.name}: {workText(p.work)}. It is kept and comes back if they get it again.
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {preview.people.length > 0 && (
        <details>
          <summary className={page.muted}>
            Each person’s setting before and after ({n(preview.people.length)})
          </summary>
          <ul className={page.list}>
            {preview.people.map((p) => (
              <li key={p.enrollment_id}>
                {p.name}:{' '}
                {p.modules
                  .map(
                    (m) =>
                      `${m.title} ${m.own_before ? `Always ${m.own_before}` : 'follows group'} → Always ${m.own_after}`,
                  )
                  .join('; ')}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
