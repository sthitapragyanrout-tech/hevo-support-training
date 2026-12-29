import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { adminApi, type CourseGroupModules } from './adminApi'
import { useImpact } from './impact'
import { ImpactLists } from './ImpactPreview'
import { LessonChoices } from './LessonChoices'
import { useQuery } from './useQuery'
import page from './enrollment.module.css'
import styles from './people.module.css'

interface Props {
  courseId: number
  /** May change it (the server checks too); without it the settings are only shown. */
  canEdit: boolean
}

type Group = CourseGroupModules['groups'][number]

/** Which modules and lessons each group (L1, L2, …) gets on this course. An intern's own setting, set on
 * the Enrollments page, wins over their group's. */
export function GroupModulesPanel({ courseId, canEdit }: Props) {
  const loaded = useQuery(() => adminApi.courseGroupModules(courseId), `group-modules:${courseId}`)
  const [editing, setEditing] = useState<Group | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const data = loaded.data
  if (!data || (data.groups.length === 0 && !loaded.loading)) {
    return data ? (
      <section className={styles.section} aria-labelledby="group-modules">
        <h2 id="group-modules">Modules by group</h2>
        <p className={styles.sub}>No group includes this course yet. Add it to one under Groups.</p>
      </section>
    ) : null
  }
  return (
    <section className={styles.section} aria-labelledby="group-modules">
      <h2 id="group-modules">Modules by group</h2>
      <p className={styles.sub}>
        Which modules and lessons each group gets. Someone’s own setting (on the Enrollments page) wins over
        their group’s.
      </p>
      <ul className={styles.rows}>
        {data.groups.map((g) => {
          const without = data.modules.flatMap((m) =>
            g.off_module_ids.includes(m.id)
              ? [m.title]
              : (m.lessons ?? [])
                  .filter((l) => g.off_lesson_ids?.includes(l.id))
                  .map((l) => `${m.title} › ${l.title}`),
          )
          return (
            <li key={g.id}>
              <div>
                <strong>{g.name}</strong>
                <p className={styles.sub}>
                  {without.length === 0 ? 'Every module.' : `Without ${without.join(', ')}.`}{' '}
                  {g.people} {g.people === 1 ? 'person' : 'people'}.
                  {!g.linked && ' No longer includes this course; its settings are kept.'}
                </p>
              </div>
              {canEdit && g.linked && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setDone(null)
                    setEditing(g)
                  }}
                >
                  Change…
                </button>
              )}
            </li>
          )
        })}
      </ul>
      {done && <p role="status">{done}</p>}
      {editing && (
        <GroupModulesDialog
          courseId={courseId}
          group={editing}
          modules={data.modules}
          onClose={() => setEditing(null)}
          onDone={(message) => {
            setEditing(null)
            setDone(message)
            loaded.reload()
          }}
        />
      )}
    </section>
  )
}

const same = (a: number[], b: number[]) => a.length === b.length && a.every((id) => b.includes(id))

const flip = (id: number) => (list: number[]) =>
  list.includes(id) ? list.filter((x) => x !== id) : [...list, id]

function GroupModulesDialog({
  courseId,
  group,
  modules,
  onClose,
  onDone,
}: {
  courseId: number
  group: Group
  modules: CourseGroupModules['modules']
  onClose: () => void
  onDone: (message: string) => void
}) {
  const [off, setOff] = useState<number[]>(group.off_module_ids)
  const lessonsBefore = group.off_lesson_ids ?? []
  const [lessonsOff, setLessonsOff] = useState<number[]>(lessonsBefore)
  const impact = useImpact((token) =>
    adminApi.setGroupModules(courseId, group.id, off, lessonsOff, token),
  )
  const reviewing = impact.preview !== null
  const unchanged = same(off, group.off_module_ids) && same(lessonsOff, lessonsBefore)

  async function confirm() {
    if (await impact.confirm()) onDone(`Saved the modules for ${group.name}.`)
  }

  return (
    <Dialog
      title={`Modules for ${group.name}`}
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
            disabled={impact.busy || unchanged || off.length === modules.length}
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
          <ImpactLists preview={impact.preview} />
        </div>
      ) : (
        <div className={page.stack}>
          <p className={page.note}>
            Tick the modules and lessons everyone in {group.name} gets. Someone’s own setting isn’t
            changed.
          </p>
          <fieldset className={page.modules}>
            <legend className="sr-only">Modules</legend>
            <ul>
              {modules.map((m) => (
                <li key={m.id}>
                  <label>
                    <input
                      type="checkbox"
                      checked={!off.includes(m.id)}
                      onChange={() => setOff(flip(m.id))}
                    />
                    {m.title}
                  </label>
                  {!off.includes(m.id) && (
                    <LessonChoices
                      module={m.title}
                      total={m.lessons?.length ?? 0}
                      off={(m.lessons ?? []).filter((l) => lessonsOff.includes(l.id)).length}
                    >
                      <ul>
                        {(m.lessons ?? []).map((l) => (
                          <li key={l.id}>
                            <label>
                              <input
                                type="checkbox"
                                checked={!lessonsOff.includes(l.id)}
                                onChange={() => setLessonsOff(flip(l.id))}
                              />
                              {l.title}
                            </label>
                          </li>
                        ))}
                      </ul>
                    </LessonChoices>
                  )}
                </li>
              ))}
            </ul>
          </fieldset>
          {off.length === modules.length && (
            <p className={page.note}>A group needs at least one module.</p>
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
