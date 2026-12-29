import type { ModuleWithLessons } from './adminApi'
import { LessonChoices } from './LessonChoices'
import page from './enrollment.module.css'

/** What is chosen: the ticked modules, and the lessons switched off. */
export interface ModulePick {
  ticked: number[]
  lessonsOff: number[]
}

interface Props {
  modules: ModuleWithLessons[]
  pick: ModulePick
  onChange: (pick: ModulePick) => void
  legend?: string
}

/** Everything on: how a checklist starts. */
export const everything = (modules: ModuleWithLessons[]): ModulePick => ({
  ticked: modules.map((m) => m.id),
  lessonsOff: [],
})

/** The request fragment for a choice: nothing when everything is ticked (the default), so an
 * untouched checklist enrolls on the whole course. */
export function moduleBody(
  modules: ModuleWithLessons[],
  pick: ModulePick,
): { module_ids?: number[]; off_lesson_ids?: number[] } {
  return {
    ...(pick.ticked.length < modules.length ? { module_ids: pick.ticked } : {}),
    ...(pick.lessonsOff.length > 0 ? { off_lesson_ids: pick.lessonsOff } : {}),
  }
}

/** Which modules of a course the learner gets, and which lessons in them. A course of one module
 * with one lesson has nothing to choose. */
export function ModuleChecklist({ modules, pick, onChange, legend = 'Modules they get' }: Props) {
  if (modules.length < 2 && (modules[0]?.lessons?.length ?? 0) < 2) return null
  const { ticked, lessonsOff } = pick
  const on = new Set(ticked)
  const off = new Set(lessonsOff)

  function toggle(id: number) {
    // Keep course order, whatever order they were ticked in.
    onChange({
      ...pick,
      ticked: modules.filter((m) => (m.id === id ? !on.has(id) : on.has(m.id))).map((m) => m.id),
    })
  }

  function toggleLesson(id: number) {
    onChange({
      ...pick,
      lessonsOff: off.has(id) ? lessonsOff.filter((l) => l !== id) : [...lessonsOff, id],
    })
  }

  return (
    <fieldset className={page.modules}>
      <legend>
        {legend}{' '}
        <span className={page.muted}>
          · {ticked.length} of {modules.length}
        </span>
      </legend>
      <span className={page.moduleShortcuts}>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => onChange({ ...pick, ticked: modules.map((m) => m.id) })}
        >
          All
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => onChange({ ...pick, ticked: [] })}
        >
          None
        </button>
      </span>
      <ul>
        {modules.map((m) => {
          const lessons = m.lessons ?? []
          return (
            <li key={m.id}>
              <label>
                <input type="checkbox" checked={on.has(m.id)} onChange={() => toggle(m.id)} />
                {m.title}
              </label>
              {on.has(m.id) && (
                <LessonChoices
                  module={m.title}
                  total={lessons.length}
                  off={lessons.filter((l) => off.has(l.id)).length}
                >
                  <ul>
                    {lessons.map((l) => (
                      <li key={l.id}>
                        <label>
                          <input
                            type="checkbox"
                            checked={!off.has(l.id)}
                            onChange={() => toggleLesson(l.id)}
                          />
                          {l.title}
                        </label>
                      </li>
                    ))}
                  </ul>
                </LessonChoices>
              )}
            </li>
          )
        })}
      </ul>
      {ticked.length === 0 && (
        <p className={page.bad} role="alert">
          Tick at least one module.
        </p>
      )}
    </fieldset>
  )
}
