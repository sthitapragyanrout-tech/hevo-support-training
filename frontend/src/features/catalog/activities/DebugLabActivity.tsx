import { useEffect, useRef } from 'react'

import { Icon } from '../../../components/Icon'
import { ProgressBar } from '../../../components/ProgressBar'
import { useAuth } from '../../../lib/auth'
import { useCourse } from '../courseContext'
import { ActivityShell } from './ActivityShell'
import styles from './DebugLabActivity.module.css'
import { debugLabLaunch, debugLabScore, debugLabStatus, debugLabWhere, formatMinutes } from './debugLabFormat'
import type { RendererProps } from './types'

/** How Debug Lab names where an incident stands, in plain words. */
const INCIDENT_STATE: Record<string, string> = {
  not_started: 'Not started',
  assigned: 'Not started',
  injected: 'In progress',
  returned: 'Sent back for more work',
  submitted: 'Submitted',
  graded: 'Reviewed',
}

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

  const incidents = item?.incidents ?? []
  const panel = (
    <div className={styles.box}>
      <p className={styles.lead}>
        Build a real Hevo pipeline on your own practice database, then work the incidents that break
        it the way you would a customer ticket: find the cause, fix it, and write the reply.
      </p>
      <ol className={styles.steps} aria-label="How it works">
        <li>
          <strong>Build</strong>
          <span>Set up your sandbox and pipeline to Snowflake</span>
        </li>
        <li>
          <strong>Investigate</strong>
          <span>Each incident breaks something real on your pipeline</span>
        </li>
        <li>
          <strong>Write it up</strong>
          <span>Cause, fix, screenshots and the customer reply</span>
        </li>
      </ol>
      <p className={styles.needs}>
        <Icon name="bulb" size={14} /> Before you start: connect Pritunl and keep Debug Lab’s laptop
        helper running (Debug Lab shows you how the first time).
      </p>
      {item && item.total != null && item.total > 0 && (
        <div className={styles.progress}>
          <span>
            Incidents: {item.done} / {item.total}
          </span>
          <ProgressBar value={item.done} max={item.total} label={`${activity.title} incidents`} />
        </div>
      )}
      {incidents.length > 0 && (
        <ul className={styles.incidents} aria-label={`Incidents in ${activity.title}`}>
          {incidents.map((i) => (
            <li key={i.id}>
              <span>{i.title || i.id}</span>
              <span className={styles.state}>
                {INCIDENT_STATE[i.status] ?? i.status}
                {formatMinutes(i.minutes) ? ` · ${formatMinutes(i.minutes)}` : ''}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )

  return (
    <ActivityShell icon="tool" title={activity.title} meta={meta} done={done} panel={panel}>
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
