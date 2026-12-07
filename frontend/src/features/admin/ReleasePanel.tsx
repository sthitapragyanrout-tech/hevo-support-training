import { useState } from 'react'
import { Link } from 'react-router-dom'

import { formatWhen } from '../catalog/activities/quizSchedule'
import { ConfirmDialog } from '../studio/ConfirmDialog'
import { adminApi, type QuizRelease } from './adminApi'
import styles from './ReleasePanel.module.css'

interface Props {
  quizId: number
  release: QuizRelease
  /** May publish (the server checks too); without it the button isn't shown. */
  canPublish: boolean
  /** May mark written answers; without it the marking-queue link isn't shown. */
  canMark: boolean
  onDone: () => void
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** Why publishing has to wait, in plain words (null: it doesn't). */
function waitingFor(release: QuizRelease): string | null {
  const running = release.in_progress
  if (running.length === 1) {
    const r = running[0]
    return `Waiting for ${r.learner} to finish${r.deadline ? ` (their time ends ${formatWhen(Date.parse(r.deadline))})` : ''}.`
  }
  if (running.length > 1) return `Waiting for ${running.length} learners to finish.`
  if (release.ready === 0 && release.awaiting_marks > 0) {
    return `Waiting for a mentor to mark ${plural(release.awaiting_marks, 'attempt', 'attempts')}.`
  }
  if (release.ready === 0) {
    return release.published > 0 ? 'All results are published.' : 'Nothing to publish yet.'
  }
  return null
}

/** A scheduled quiz's results stay hidden from learners until an admin publishes them. This says
 * how many are ready and, if publishing has to wait, why; and publishes. */
export function ReleasePanel({ quizId, release, canPublish, canMark, onDone }: Props) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)
  const wait = waitingFor(release)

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
        Learners see only that they submitted until you publish. Once the quiz has closed and
        everyone has finished, they can also look back at their own answers.
      </p>
      <dl className={styles.counts}>
        <div>
          <dt>Ready to publish</dt>
          <dd>{release.ready}</dd>
        </div>
        <div>
          <dt>Waiting for marks</dt>
          <dd>{release.awaiting_marks}</dd>
        </div>
        <div>
          <dt>Taking it now</dt>
          <dd>{release.in_progress.length}</dd>
        </div>
        <div>
          <dt>Published</dt>
          <dd>{release.published}</dd>
        </div>
      </dl>
      {wait && <p className={styles.sub}>{wait}</p>}
      {!wait && release.awaiting_marks > 0 && (
        // Marked results don't wait for the rest: those are published later, once marked.
        <p className={styles.sub}>
          {plural(release.awaiting_marks, 'attempt is', 'attempts are')} still waiting for marks.
          You can publish the marked ones now and the rest once they are marked.
        </p>
      )}
      {release.awaiting_marks > 0 && canMark && (
        <p className={styles.sub}>
          <Link to="/admin/ratings">Open the marking queue</Link>
        </p>
      )}
      {canPublish && release.ready > 0 && (
        <div className={styles.actions}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!release.can_publish || busy}
            onClick={() => setConfirming(true)}
          >
            Publish {plural(release.ready, 'result', 'results')}
          </button>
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
          title={`Publish ${plural(release.ready, 'result', 'results')}?`}
          confirmLabel="Publish"
          busy={busy}
          onConfirm={() => void publish()}
          onCancel={() => setConfirming(false)}
        >
          {plural(release.ready, 'learner', 'learners')} will see their final score, their marks,
          the correct answers, the reference answers and the mentor’s feedback.
          {release.awaiting_marks > 0 &&
            ` ${plural(release.awaiting_marks, 'attempt', 'attempts')} still waiting for marks ${release.awaiting_marks === 1 ? 'stays' : 'stay'} hidden until you publish again.`}
        </ConfirmDialog>
      )}
    </section>
  )
}
