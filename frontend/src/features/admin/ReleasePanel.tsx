import { useState } from 'react'
import { Link } from 'react-router-dom'

import { formatWhen } from '../catalog/activities/quizSchedule'
import { ConfirmDialog } from '../studio/ConfirmDialog'
import { adminApi, type QuizRelease } from './adminApi'
import styles from './ReleasePanel.module.css'

interface Props {
  quizId: number
  release: QuizRelease
  /** `progress.manage_exams`: may publish (the server checks too). */
  canPublish: boolean
  onDone: () => void
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** A scheduled quiz's results are held from learners until an admin publishes them. This says
 * what is ready, what still needs a mentor, and who is still taking it, and publishes. */
export function ReleasePanel({ quizId, release, canPublish, onDone }: Props) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)

  async function publish() {
    setBusy(true)
    setProblem(null)
    try {
      const reply = await adminApi.publishResults(quizId)
      setDone(`Published ${plural(reply.published, 'result', 'results')}.`)
      setConfirming(false)
      onDone()
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'That didn’t work. Please try again.')
      setConfirming(false)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className={styles.panel} aria-labelledby={`release-${quizId}`}>
      <h2 id={`release-${quizId}`} className={styles.title}>
        Results
      </h2>
      <p className={styles.lead}>
        Learners see only that they submitted until you publish.{' '}
        {release.review_open
          ? 'The quiz has closed, so they can now see their own answers (no marks).'
          : release.closes_at
            ? `After it closes (${formatWhen(Date.parse(release.closes_at))}) and every attempt is finished, they can see their own answers.`
            : ''}
      </p>
      <dl className={styles.counts}>
        <div>
          <dt>Ready to publish</dt>
          <dd>{release.ready}</dd>
        </div>
        <div>
          <dt>Awaiting mentor marks</dt>
          <dd>{release.awaiting_marks}</dd>
        </div>
        <div>
          <dt>In progress</dt>
          <dd>{release.in_progress.length}</dd>
        </div>
        <div>
          <dt>Published</dt>
          <dd>{release.published}</dd>
        </div>
      </dl>
      {release.in_progress.length > 0 && (
        <div>
          <p className={styles.sub}>Still taking it (holding back review and publishing):</p>
          <ul className={styles.list}>
            {release.in_progress.map((r) => (
              <li key={r.learner_id}>
                <Link to={`/admin/results/learners/${r.learner_id}`}>{r.learner}</Link>
                {r.deadline ? ` · ends ${formatWhen(Date.parse(r.deadline))}` : ' · no time limit'}
              </li>
            ))}
          </ul>
        </div>
      )}
      {release.awaiting_marks > 0 && (
        <p className={styles.sub}>
          <Link to="/admin/ratings">Open the marking queue</Link> to finish the written answers.
        </p>
      )}
      {canPublish && (
        <div className={styles.actions}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!release.can_publish || busy}
            onClick={() => setConfirming(true)}
          >
            Publish results
          </button>
          {!release.can_publish && release.blocking && (
            <span className={styles.sub}>{release.blocking}</span>
          )}
        </div>
      )}
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}
      {done && <p role="status">{done}</p>}
      {confirming && (
        <ConfirmDialog
          title="Publish these results?"
          confirmLabel="Publish"
          busy={busy}
          onConfirm={() => void publish()}
          onCancel={() => setConfirming(false)}
        >
          {plural(release.ready, 'learner', 'learners')} will see their final score, marks, correct
          answers, reference answers and mentor feedback. This can’t be undone here.
        </ConfirmDialog>
      )}
    </section>
  )
}
