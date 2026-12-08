import { useEffect, useRef } from 'react'

import { Icon } from '../../../components/Icon'
import { useAuth } from '../../../lib/auth'
import { useCourse } from '../courseContext'
import { ActivityShell } from './ActivityShell'
import styles from './DebugLabActivity.module.css'
import { debugLabLaunch, debugLabScore, debugLabStatus, debugLabWhere } from './debugLabFormat'
import type { RendererProps } from './types'

/** Incidents worked in Debug Lab, a separate app. It completes there: once every incident
 * switched on for this source and part has been submitted, Debug Lab reports it and the tool
 * marks the activity complete. The row only says where things stand and opens the lab. */
export function DebugLabActivity({ activity }: RendererProps) {
  const { progress, preview } = useCourse()
  const { user } = useAuth()
  const done = progress.activities[activity.id] === 'completed'
  const item = progress.debugLab[activity.id]
  const setUp = Boolean(user?.debug_lab_url)
  const score = debugLabScore(item)
  const opened = useRef(false)

  // Work is reported by Debug Lab while the learner is over there; look again on coming back.
  const { refresh } = progress
  useEffect(() => {
    if (done) return
    const back = () => {
      if (opened.current && document.visibilityState === 'visible') void refresh()
    }
    document.addEventListener('visibilitychange', back)
    return () => document.removeEventListener('visibilitychange', back)
  }, [done, refresh])

  const meta = [
    `Debug Lab · ${debugLabWhere(activity.config)}`,
    preview ? 'Preview — nothing is recorded' : debugLabStatus(item, done),
    ...(score && !preview ? [`Score ${score}`] : []),
    activity.is_required ? 'Required' : 'Optional',
  ].join(' · ')

  return (
    <ActivityShell icon="tool" title={activity.title} meta={meta} done={done}>
      {!setUp ? (
        <span className={styles.note}>Debug Lab isn’t set up here</span>
      ) : preview || !progress.available ? (
        <button type="button" className="btn btn-sm" disabled title="Opens Debug Lab for learners">
          Open Debug Lab <Icon name="external" size={14} />
        </button>
      ) : (
        <a
          href={debugLabLaunch(activity.id)}
          target="_blank"
          rel="noopener"
          className={done ? 'btn btn-ghost btn-sm' : 'btn btn-primary btn-sm'}
          onClick={() => {
            opened.current = true
          }}
        >
          Open Debug Lab <Icon name="external" size={14} />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      )}
    </ActivityShell>
  )
}
