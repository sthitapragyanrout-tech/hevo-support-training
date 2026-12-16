import { useState } from 'react'

import {
  DEBUG_LAB_PARTS,
  DEBUG_LAB_SOURCES,
  PART_A_ONLY,
} from '../catalog/activities/debugLabFormat'
import type { EditorProps } from './QuizEditor'
import styles from './BotSimEditor.module.css'
import { useConfigWriter } from './useConfigWriter'

/** Which Debug Lab work this activity stands for: a source and a part. It completes when the
 * learner has submitted every incident switched on for that source and part in Debug Lab. */
export function DebugLabEditor({ activity, disabled, save }: EditorProps) {
  const config = activity.config
  const source = typeof config.source === 'string' ? config.source : 'mysql'
  const part = typeof config.part === 'string' ? config.part : 'A'
  const write = useConfigWriter(config, (next) => save({ config: next }))
  const [problem, setProblem] = useState<string | null>(null)

  function run(task: Promise<void>) {
    setProblem(null)
    task.catch((err) => setProblem(err instanceof Error ? err.message : 'That didn’t save.'))
  }

  return (
    <div className={styles.editor}>
      <div className={styles.row}>
        <div className={styles.field}>
          <label htmlFor={`lab-source-${activity.id}`}>Source</label>
          <select
            id={`lab-source-${activity.id}`}
            className="input"
            value={source}
            disabled={disabled}
            onChange={(e) => {
              const next = e.target.value
              // Sources with only Part A can't keep Part B.
              run(
                write((cfg) => ({
                  ...cfg,
                  source: next,
                  ...(PART_A_ONLY.has(next) ? { part: 'A' } : {}),
                })),
              )
            }}
          >
            {Object.entries(DEBUG_LAB_SOURCES).map(([key, name]) => (
              <option key={key} value={key}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <div className={styles.field}>
          <label htmlFor={`lab-part-${activity.id}`}>Part</label>
          <select
            id={`lab-part-${activity.id}`}
            className="input"
            value={part}
            disabled={disabled}
            onChange={(e) => run(write((cfg) => ({ ...cfg, part: e.target.value })))}
          >
            {Object.entries(DEBUG_LAB_PARTS).map(([key, name]) => (
              <option key={key} value={key} disabled={key === 'B' && PART_A_ONLY.has(source)}>
                Part {key}: {name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <p className={styles.hint}>
        Learners open Debug Lab from the lesson. This completes once they have submitted every
        incident switched on for this source and part there; the trainer’s grades count toward the
        course score only if the certificate settings give Debug Lab a weight.
      </p>
      {problem && (
        <p role="alert" className={styles.warn}>
          {problem}
        </p>
      )}
    </div>
  )
}
