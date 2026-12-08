import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { DataTable, type Column } from '../../components/DataTable'
import { PageState } from '../../components/PageState'
import { useCan } from '../../lib/capabilities'
import { CAN } from '../../lib/capabilityKeys'
import { AdminPage } from './AdminPage'
import { ExamActionDialog } from './ExamActionDialog'
import { ExamSchedulePanel } from './ExamSchedulePanel'
import { examActions, examStatusText } from './examText'
import { ReleasePanel } from './ReleasePanel'
import { adminApi, type QuizLearnerRow } from './adminApi'
import { formatWhen, percent, statusLabel } from './format'
import { useQuery } from './useQuery'
import styles from './results.module.css'

/** One quiz's results. For a scheduled quiz this is the one page an admin runs the exam from:
 * everyone who can take it, where each stands in plain words, the two actions an admin may need
 * (let someone start, or give them more time), and publishing the results. */
export function QuizDetailPage() {
  const { activityId = '' } = useParams()
  const canManageExams = useCan(CAN.manageExams)
  const canMark = useCan(CAN.rateSimulations)
  const { data, loading, error, errorStatus, reload } = useQuery(
    () => adminApi.quiz(activityId),
    `quiz-${activityId}`,
  )
  const [acting, setActing] = useState<{
    kind: 'unlock' | 'retake' | 'addTime'
    row: QuizLearnerRow
  } | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  // When the page was loaded; it reloads after every change, so this stays current enough.
  const [loadedAt, setLoadedAt] = useState(() => Date.now())

  if (loading) return <PageState kind="loading" />
  if (errorStatus === 404) return <PageState kind="empty" title="Quiz not found" />
  if (error || !data) {
    return (
      <PageState kind="error" title="Couldn’t load this quiz" onRetry={reload}>
        {error}
      </PageState>
    )
  }

  const scheduled = Boolean(data.release)
  const columns: Column<QuizLearnerRow>[] = [
    {
      key: 'learner',
      header: 'Learner',
      render: (l) => (
        <span className={styles.person}>
          <strong>{l.name}</strong>
          {l.name !== l.email && <span className={styles.sub}>{l.email}</span>}
        </span>
      ),
    },
    {
      key: 'state',
      header: 'Status',
      render: (l) =>
        scheduled ? (
          <span>{examStatusText(l.release_status, l.run, loadedAt)}</span>
        ) : (
          <span className={`${styles.status} ${styles[`s_${l.state}`]}`}>
            {l.awaiting_review ? 'Awaiting review' : statusLabel(l.state, 'mcq')}
          </span>
        ),
    },
    {
      key: 'attempts',
      header: data.max_attempts > 0 ? `Attempts (of ${data.max_attempts})` : 'Attempts',
      align: 'end',
      render: (l) => l.attempts,
    },
    {
      key: 'best',
      header: scheduled ? 'Score' : 'Best',
      align: 'end',
      render: (l) => percent(l.best_score),
    },
    {
      key: 'last',
      header: 'Last attempt',
      hideOnMobile: true,
      render: (l) => formatWhen(l.last_attempt_at),
    },
  ]
  // Written answers are marked by a mentor: each marked attempt opens its per-question marks.
  if (data.learners.some((l) => l.marked && l.marked.length > 0)) {
    columns.push({
      key: 'marked',
      header: 'Marks',
      render: (l) => {
        const marked = l.marked ?? []
        if (marked.length === 0) return null
        return (
          <span className={styles.rowActions}>
            {marked.map((m) => (
              <Link
                key={m.review_id}
                to={`/admin/ratings/quiz/${m.review_id}`}
                aria-label={`View breakdown of ${l.name}’s attempt ${m.number}`}
              >
                {marked.length === 1 ? 'View breakdown' : `Attempt ${m.number}`}
              </Link>
            ))}
          </span>
        )
      },
    })
  }
  if (scheduled && canManageExams) {
    columns.push({
      key: 'actions',
      header: 'Actions',
      render: (l) => {
        const can = examActions(l)
        return (
          <span className={styles.rowActions}>
            {can.unlock && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setActing({ kind: 'unlock', row: l })}
              >
                Let them start…
              </button>
            )}
            {can.retake && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setActing({ kind: 'retake', row: l })}
              >
                Allow a retake…
              </button>
            )}
            {can.addTime && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setActing({ kind: 'addTime', row: l })}
              >
                Add time…
              </button>
            )}
          </span>
        )
      },
    })
  }

  return (
    <AdminPage
      eyebrow="Results · Quizzes"
      title={data.title}
      hint={`${data.course} · ${data.lesson}`}
      actions={
        <Link to="/admin/results/quizzes" className="btn">
          All quizzes
        </Link>
      }
    >
      {data.schedule && data.release && (
        <ExamSchedulePanel
          quizId={data.id}
          schedule={data.schedule}
          release={data.release}
          learners={data.learners}
          canEdit={canManageExams}
          onDone={() => {
            setLoadedAt(Date.now())
            reload()
          }}
        />
      )}
      {data.release && (
        <ReleasePanel
          quizId={data.id}
          release={data.release}
          canPublish={canManageExams}
          canMark={canMark}
          onDone={() => reload()}
        />
      )}
      {message && (
        <p role="status" className={styles.sub}>
          {message}
        </p>
      )}
      <DataTable
        label={scheduled ? `Learners for ${data.title}` : `Learners who tried ${data.title}`}
        columns={columns}
        rows={data.learners}
        rowKey={(l) => l.user_id}
        rowHref={(l) => `/admin/results/learners/${l.user_id}`}
        empty={
          scheduled ? 'Nobody is enrolled on this quiz yet.' : 'Nobody has tried this quiz yet.'
        }
      />
      {acting && (
        <ExamActionDialog
          kind={acting.kind}
          learnerId={acting.row.user_id}
          learnerName={acting.row.name}
          quizId={data.id}
          onClose={() => setActing(null)}
          onDone={(text) => {
            setActing(null)
            setMessage(text)
            setLoadedAt(Date.now())
            reload()
          }}
        />
      )}
    </AdminPage>
  )
}
