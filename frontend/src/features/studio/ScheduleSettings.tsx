import { useState } from 'react'

import { fromLocalInput, toLocalInput } from '../../lib/dateInput'
import { AutosaveField } from './AutosaveField'
import styles from './ScheduleSettings.module.css'

type Config = Record<string, unknown>

interface Props {
  activityId: number
  config: Config
  disabled: boolean
  /** An admin set this quiz's times on its results page: these aren't the ones used. */
  setByAdmin?: boolean
  /** Apply a change to the latest working copy of the config (see `useConfigWriter`). */
  write: (change: (cfg: Config) => Config) => Promise<void>
}

function zoneName(): string {
  const part = new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' })
    .formatToParts(new Date())
    .find((p) => p.type === 'timeZoneName')
  return part?.value ?? 'local time'
}

/** When a quiz may be started and how long an attempt lasts. Every part is optional; with any of
 * them set, learners get the questions only when they start, and the server keeps the time. */
export function ScheduleSettings({ activityId, config, disabled, setByAdmin, write }: Props) {
  const [problem, setProblem] = useState<string | null>(null)
  const zone = zoneName()

  function save(key: 'opens_at' | 'closes_at', value: string) {
    setProblem(null)
    const iso = fromLocalInput(value)
    const opens = key === 'opens_at' ? iso : (config.opens_at as string | null | undefined)
    const closes = key === 'closes_at' ? iso : (config.closes_at as string | null | undefined)
    if (opens && closes && Date.parse(closes) <= Date.parse(opens)) {
      setProblem('The closing time must be after the opening time.')
      return
    }
    write((cfg) => {
      const out = { ...cfg, [key]: iso }
      if (iso === null) delete out[key]
      return out
    }).catch((err) =>
      setProblem(err instanceof Error ? err.message : 'That didn’t save. Please try again.'),
    )
  }

  async function saveLimit(text: string) {
    const trimmed = text.trim()
    if (trimmed === '') {
      await write((cfg) => {
        const out = { ...cfg }
        delete out.time_limit_minutes
        return out
      })
      return
    }
    const minutes = Number(trimmed)
    if (!Number.isInteger(minutes) || minutes < 1 || minutes > 600) {
      throw new Error('Enter whole minutes from 1 to 600, or leave it empty for no limit.')
    }
    await write((cfg) => ({ ...cfg, time_limit_minutes: minutes }))
  }

  const limit = config.time_limit_minutes
  return (
    <fieldset className={styles.schedule} disabled={disabled}>
      <legend className={styles.legend}>Schedule (optional)</legend>
      <p className={styles.hint}>
        Set any of these to run the quiz as a timed exam: learners get the questions only once they
        start, refreshing doesn’t reset their time, and their answers are saved as they go. Times
        are in {zone}.
      </p>
      {setByAdmin && (
        <p role="note" className={styles.hint}>
          An admin has set this quiz’s schedule on its results page, so these times aren’t used.
          They apply again if the admin goes back to the course’s times.
        </p>
      )}
      <div className={styles.row}>
        {(['opens_at', 'closes_at'] as const).map((key) => (
          <div className={styles.field} key={key}>
            <label htmlFor={`${key}-${activityId}`}>
              {key === 'opens_at' ? 'Opens at' : 'Closes at'}
            </label>
            <input
              id={`${key}-${activityId}`}
              className="input"
              type="datetime-local"
              value={toLocalInput(config[key])}
              onChange={(e) => save(key, e.target.value)}
            />
          </div>
        ))}
        <div className={styles.field}>
          <AutosaveField
            label="Time limit (minutes)"
            type="number"
            value={typeof limit === 'number' ? String(limit) : ''}
            disabled={disabled}
            onSave={saveLimit}
            hint="Empty: no limit."
          />
        </div>
      </div>
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}
    </fieldset>
  )
}
