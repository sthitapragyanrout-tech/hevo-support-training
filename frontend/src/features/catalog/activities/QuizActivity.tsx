import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { progressApi, type Answer, type AttemptResult } from '../../../lib/api'
import { useAuth } from '../../../lib/auth'
import { useCourse } from '../courseContext'
import { pluralize } from '../treeUtils'
import { ActivityShell } from './ActivityShell'
import { useAwayCounter, type AwayState } from './awayTracker'
import styles from './QuizActivity.module.css'
import { QuizResults } from './QuizResults'
import { clearDraft, draftKey, loadDraft, saveDraft } from './quizDraft'
import { QuizRun } from './QuizRun'
import { blankAnswers, parseQuestions, percent } from './quizTypes'
import type { RendererProps } from './types'

type View = 'closed' | 'run' | 'results'

/** Take the quiz one question at a time; the server judges it. Passing
 * completes the activity. Using every attempt without a pass finishes it too —
 * grayed out, the lesson free to continue, every score kept. Sits in the same
 * activity frame as every other type. */
export function QuizActivity({ activity }: RendererProps) {
  const { progress, preview } = useCourse()
  const { user } = useAuth()
  const questions = useMemo(() => parseQuestions(activity.config), [activity.config])
  const passMark =
    typeof activity.config.pass_threshold === 'number' ? activity.config.pass_threshold : 0.7

  const state = progress.activities[activity.id]
  const passed = state === 'completed'
  const exhausted = state === 'exhausted'
  const summary = progress.attempts[activity.id]
  const attemptsLeft: number | null = summary
    ? summary.attempts_left
    : activity.max_attempts > 0
      ? activity.max_attempts
      : null
  // Written answers still waiting to be marked: no second try until they are.
  const pending = summary?.pending === true
  const canTryAgain = !passed && !exhausted && !pending && attemptsLeft !== 0

  const [view, setView] = useState<View>('closed')
  const [picks, setPicks] = useState<Answer[]>(() => blankAnswers(questions))
  const [result, setResult] = useState<AttemptResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [startStep, setStartStep] = useState(0)
  const canRecord = progress.available && !preview
  // Copy and paste are turned off for this quiz (the learner is told). For a real attempt the
  // server also notes the setting at Start, and how often they leave goes with the submit.
  const noCopyPaste = activity.config.no_copy_paste === true
  const examAttempt = noCopyPaste && canRecord
  const onScreen = useRef(0) // the question being shown, 0-based

  // Unsent answers are kept in this browser (per person and quiz) so a reload doesn't lose them.
  const key = canRecord && user ? draftKey(user.id, activity.id) : null
  // Read on every render (a small local read); bumping this after a save or clear re-renders.
  const [, setDraftEdits] = useState(0)
  const hasDraft = key ? loadDraft(key, questions.length) !== null : false
  const latest = useRef({ picks, away: undefined as AwayState | undefined })
  const persist = useCallback(() => {
    if (!key || view !== 'run') return
    const { picks: answers, away: record } = latest.current
    saveDraft(key, { picks: answers, step: onScreen.current, t: record })
  }, [key, view])

  const away = useAwayCounter(
    view === 'run' && examAttempt,
    () => onScreen.current + 1,
    (record) => {
      latest.current.away = record
      persist()
    },
  )

  useEffect(() => {
    latest.current.picks = picks
    persist()
  }, [picks, persist])

  function forgetDraft() {
    if (key) clearDraft(key)
    setDraftEdits((n) => n + 1)
  }

  const requirement = activity.is_required ? 'Required' : 'Optional'
  const tries = summary ? pluralize(summary.count, 'attempt') : null
  const meta = pending
    ? `Quiz · Written answers awaiting review · ${requirement}`
    : passed
      ? `Quiz · Passed · best ${percent(summary?.best_score ?? 1)} · ${requirement}`
      : exhausted
        ? `Quiz · Not passed · best ${percent(summary?.best_score ?? 0)} · all attempts used · ${requirement}`
        : summary
          ? [
              'Quiz',
              `Best ${percent(summary.best_score)}`,
              attemptsLeft === null ? tries : `${pluralize(attemptsLeft, 'attempt')} left`,
              requirement,
            ].join(' · ')
          : `Quiz · ${pluralize(questions.length, 'question')} · Pass mark ${percent(passMark)} · ${requirement}`

  function choose(question: number, choice: number, multiple: boolean) {
    setPicks((current) =>
      current.map((p, i) => {
        if (i !== question || typeof p === 'string') return p
        if (!multiple) return [choice]
        return p.includes(choice) ? p.filter((c) => c !== choice) : [...p, choice].sort()
      }),
    )
  }

  function write(question: number, text: string) {
    setPicks((current) => current.map((p, i) => (i === question ? text : p)))
  }

  function start() {
    setResult(null)
    setProblem(null)
    const draft = key ? loadDraft(key, questions.length) : null
    if (key && !draft) forgetDraft() // stale or no longer fits this quiz
    const answers = draft?.picks ?? blankAnswers(questions)
    setPicks(answers)
    onScreen.current = draft?.step ?? 0
    setStartStep(draft?.step ?? 0)
    latest.current.picks = answers
    if (examAttempt) {
      latest.current.away = draft?.t
      if (draft?.t) away.restore(draft.t)
      else away.reset()
      // If this doesn't reach the server, the quiz's own setting applies at submit.
      void progressApi.startActivity(activity.id, { attempt: true }).catch(() => undefined)
    }
    // Keep the attempt from the start, so leaving and coming back offers "Continue quiz".
    if (key) {
      saveDraft(key, { picks: answers, step: onScreen.current, t: latest.current.away })
      setDraftEdits((n) => n + 1)
    }
    setView('run')
  }

  async function submit() {
    setBusy(true)
    setProblem(null)
    try {
      setResult(
        await progress.submitAttempt(activity.id, picks, examAttempt ? away.read() : undefined),
      )
      forgetDraft()
      setView('results')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'Something went wrong. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  /** Reopen the latest try's results, fetched on demand (it may be from an
   * earlier visit). */
  async function viewResults() {
    setProblem(null)
    if (result) return setView('results')
    setBusy(true)
    try {
      const report = await progressApi.attempts(activity.id)
      if (!report.latest) return setProblem('There are no attempts to show yet.')
      setResult(report.latest)
      setView('results')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t load your results.')
    } finally {
      setBusy(false)
    }
  }

  async function reset() {
    setProblem(null)
    try {
      await progress.resetAttempts(activity.id)
      forgetDraft()
      setResult(null)
      setPicks(blankAnswers(questions))
      setView('closed')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t reset the attempts.')
    }
  }

  const panel =
    view === 'run' ? (
      <QuizRun
        activityId={activity.id}
        questions={questions}
        picks={picks}
        onPick={choose}
        onWrite={write}
        onSubmit={() => void submit()}
        busy={busy}
        canRecord={canRecord}
        preview={preview}
        problem={problem}
        noCopyPaste={noCopyPaste}
        initialStep={startStep}
        onStep={(step) => {
          onScreen.current = step
          persist()
        }}
      />
    ) : view === 'results' && result ? (
      <QuizResults
        result={result}
        questions={questions}
        passMark={passMark}
        canTryAgain={canTryAgain}
        bestScore={summary?.best_score ?? result.score ?? 0}
        onTryAgain={start}
        noCopyPaste={noCopyPaste}
      />
    ) : problem ? (
      <p role="alert" className={styles.problem}>
        {problem}
      </p>
    ) : null

  const hasAttempts = Boolean(summary)

  return (
    <ActivityShell
      icon="quiz"
      title={activity.title}
      meta={meta}
      done={passed}
      muted={exhausted}
      panel={panel}
    >
      {view !== 'closed' ? (
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-expanded="true"
          onClick={() => setView('closed')}
        >
          Close
        </button>
      ) : (
        <>
          {passed && <span className={styles.passed}>Passed</span>}
          {exhausted && <span className={styles.none}>Not passed</span>}
          {hasAttempts && !preview && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={busy}
              onClick={() => void viewResults()}
            >
              View results
            </button>
          )}
          {progress.canResetAttempts && hasAttempts && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              title="Clears your attempts so you can take this quiz again"
              onClick={() => void reset()}
            >
              Reset attempts
            </button>
          )}
          {canTryAgain && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={questions.length === 0}
              onClick={start}
            >
              {hasDraft ? 'Continue quiz' : hasAttempts ? 'Try again' : 'Start quiz'}
            </button>
          )}
        </>
      )}
    </ActivityShell>
  )
}
