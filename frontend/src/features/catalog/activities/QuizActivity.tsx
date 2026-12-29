import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import {
  ApiError,
  progressApi,
  type Answer,
  type AttemptResult,
  type QuizRun as QuizRunPayload,
  type QuizRunState,
  type RunEnd,
} from '../../../lib/api'
import { useAuth } from '../../../lib/auth'
import { useCourse } from '../courseContext'
import { pluralize } from '../treeUtils'
import { ActivityShell } from './ActivityShell'
import { useAwayCounter, type AwayState } from './awayTracker'
import styles from './QuizActivity.module.css'
import { HeldResults } from './HeldResults'
import { QuizResults } from './QuizResults'
import { clearDraft, draftKey, loadDraft, saveDraft } from './quizDraft'
import { QuizRun } from './QuizRun'
import { describeSchedule, formatWhen, openness, parseSchedule } from './quizSchedule'
import { blankAnswers, parseQuestions, percent, type Question } from './quizTypes'
import type { RendererProps } from './types'

type View = 'closed' | 'run' | 'results'

/** How often a scheduled quiz's answers are sent to the server while the learner works. */
const AUTOSAVE_MS = 2000
/** At most one save every this often, however many changes, question moves or trips away. */
const SAVE_GAP_MS = 2000

/** A random id for one opening of a scheduled attempt (see `AttemptSession.page`). */
function newPageId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
}
const TIME_UP = 'Your time ran out, so your answers were submitted.'
/** How often the screen checks with the server while a scheduled attempt is open: an admin may
 * have given more time, paused it, or ended it. */
const STATE_CHECK_MS = 5000
/** What the learner is told when the attempt they had open ended without them. */
const END_TEXT: Record<RunEnd, string> = {
  submitted: 'Your attempt was submitted.',
  time_up: TIME_UP,
  ended: 'An administrator ended your attempt and submitted the answers you had saved.',
  withdrawn: 'An administrator withdrew your attempt. It doesn’t count as a try.',
}

/** Take the quiz one question at a time; the server judges it. Passing
 * completes the activity. Using every attempt without a pass finishes it too —
 * grayed out, the lesson free to continue, every score kept. Sits in the same
 * activity frame as every other type.
 *
 * A *scheduled* quiz (an opening time, a closing time and/or a time limit) works differently:
 * its questions arrive only when the learner starts, from the server, which also holds the
 * deadline; answers are saved to the server as they go, so a reload or another device carries
 * on with the same attempt and the same time left. */
export function QuizActivity({ activity }: RendererProps) {
  const { progress, preview } = useCourse()
  const { user } = useAuth()
  const plan = useMemo(() => parseSchedule(activity.config), [activity.config])
  const scheduled = plan !== null
  const treeQuestions = useMemo(() => parseQuestions(activity.config), [activity.config])
  const [runQuestions, setRunQuestions] = useState<Question[] | null>(null)
  const questions = scheduled ? (runQuestions ?? []) : treeQuestions
  // Hidden by an admin after this learner attempted it: it shows as it was, with their results,
  // and nothing to start until it is shown again. Nothing on screen says it was hidden.
  const lockedByAdmin = activity.config.locked_by_admin === true
  const questionCount =
    (scheduled || lockedByAdmin) && typeof activity.config.question_count === 'number'
      ? activity.config.question_count
      : treeQuestions.length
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
  // A scheduled quiz whose results aren't published: the learner knows only that it was submitted.
  const held = summary?.held === true
  // Results held and the quiz passed or out of tries: the server says only "submitted", and no
  // second try is offered (an admin's unlock can still give one, below).
  const submitted = state === 'submitted'
  const canTryAgain = !passed && !exhausted && !submitted && !pending && attemptsLeft !== 0

  const [view, setView] = useState<View>('closed')
  const [picks, setPicks] = useState<Answer[]>(() => blankAnswers(treeQuestions))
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

  // A scheduled quiz: where the learner stands (re-checked every 15 s, so "Opens …" turns into
  // Start on its own), and the open attempt's deadline with the server's clock offset.
  const runInfo = progress.quizRuns[activity.id]
  const inProgress = runInfo?.in_progress === true
  const unlockedUntil = runInfo?.unlocked_until ? Date.parse(runInfo.unlocked_until) : null
  const [clock, setClock] = useState(() => Date.now())
  useEffect(() => {
    if (!scheduled) return
    const id = window.setInterval(() => setClock(Date.now()), 15000)
    return () => window.clearInterval(id)
  }, [scheduled])
  const open = plan ? openness(plan, clock, unlockedUntil) : 'open'
  // An admin's unlock: one more attempt, even after the window or with the tries used up.
  const canRetake =
    scheduled && unlockedUntil !== null && unlockedUntil > clock && !passed && !pending
  const [timer, setTimer] = useState<{ deadline: number | null; offset: number } | null>(null)
  // An admin paused the open attempt: the questions are hidden and nothing is saved until resumed.
  const [paused, setPaused] = useState(false)
  // Why: "admin" (an admin paused it) or "hidden" (the quiz was hidden; said neutrally).
  const [pausedReason, setPausedReason] = useState<string | null>(null)

  // Unsent answers to an ordinary quiz are kept in this browser (per person and quiz), so a
  // reload doesn't lose them. A scheduled quiz keeps them on the server instead.
  const key = canRecord && user && !scheduled ? draftKey(user.id, activity.id) : null
  // Read on every render (a small local read); bumping this after a save or clear re-renders.
  const [, setDraftEdits] = useState(0)
  const hasDraft = key ? loadDraft(key, treeQuestions.length) !== null : false
  const latest = useRef({ picks, away: undefined as AwayState | undefined, view, paused })
  const persist = useCallback(() => {
    if (!key || view !== 'run') return
    const { picks: answers, away: record } = latest.current
    saveDraft(key, { picks: answers, step: onScreen.current, t: record })
  }, [key, view])

  const saveToServer = useRef<() => void>(() => {})
  // This opening of a scheduled attempt, and when its answers were last sent (see `saveToServer`).
  const page = useRef('')
  const lastSave = useRef(0)
  const queuedSave = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (queuedSave.current !== null) window.clearTimeout(queuedSave.current)
    },
    [],
  )
  const away = useAwayCounter(
    // Time paused by an admin isn't time away.
    view === 'run' && examAttempt && !paused,
    () => onScreen.current + 1,
    (record) => {
      latest.current.away = record
      persist()
      // A scheduled attempt sends the record as soon as the learner leaves, so a reload or a
      // closed tab can't wipe it.
      if (record.status === 'away') saveToServer.current()
    },
  )

  /** The open attempt is over without this screen submitting it: say how. */
  const finishRun = useCallback(
    (how: RunEnd | undefined) => {
      if (queuedSave.current !== null) window.clearTimeout(queuedSave.current)
      queuedSave.current = null
      setTimer(null)
      setPaused(false)
      setView('closed')
      setProblem(how ? END_TEXT[how] : TIME_UP)
      void progress.refresh()
    },
    [progress],
  )
  const timeUp = useCallback(() => finishRun('time_up'), [finishRun])

  /** Bring the screen in line with the server: the deadline as it is now (an admin may have
   * given more time), paused or not, or over. */
  const applyState = useCallback(
    (s: QuizRunState) => {
      if (s.state === 'none') return finishRun(s.last_end?.how)
      if (s.state === 'paused') setStartStep(onScreen.current)
      setPaused(s.state === 'paused')
      setPausedReason(s.state === 'paused' ? (s.paused_reason ?? 'admin') : null)
      const next = s.deadline ? Date.parse(s.deadline) : null
      const offset = Date.parse(s.server_now) - Date.now()
      setTimer((t) => (t && t.deadline === next ? t : { deadline: next, offset }))
    },
    [finishRun],
  )
  const checkState = useCallback(
    () =>
      progressApi
        .runState(activity.id)
        .then(applyState)
        .catch(() => undefined), // offline for a moment: the next check, or the server, decides
    [activity.id, applyState],
  )
  useEffect(() => {
    if (!scheduled || view !== 'run' || !canRecord) return
    const id = window.setInterval(() => void checkState(), STATE_CHECK_MS)
    return () => window.clearInterval(id)
  }, [scheduled, view, canRecord, checkState])

  /** What goes with a save or submit about leaving the quiz (exam mode only). */
  function sessionNow() {
    if (!examAttempt) return undefined
    return scheduled && page.current ? { ...away.read(), page: page.current } : away.read()
  }

  /** Send the answers so far. Throttled: a call within `SAVE_GAP_MS` of the last save is held
   * and sent once at the end of the gap, with whatever is latest by then. */
  const sendNow = useRef<() => void>(() => {})
  sendNow.current = () => {
    if (!scheduled || latest.current.view !== 'run' || !canRecord || latest.current.paused) return
    lastSave.current = Date.now()
    progressApi.saveRun(activity.id, latest.current.picks, sessionNow()).catch((err) => {
      if (!(err instanceof ApiError)) return
      const body = err.body as Record<string, unknown> | null
      if (body?.quiz_paused === true) void checkState()
      else if (err.status === 409) timeUp()
      else if (err.status === 423) setPaused(true)
      else if (err.status === 404) void checkState() // ended or withdrawn by an admin
    })
  }
  saveToServer.current = () => {
    if (queuedSave.current !== null) return
    const wait = lastSave.current + SAVE_GAP_MS - Date.now()
    if (wait <= 0) return sendNow.current()
    queuedSave.current = window.setTimeout(() => {
      queuedSave.current = null
      sendNow.current()
    }, wait)
  }

  useEffect(() => {
    latest.current.picks = picks
    latest.current.view = view
    latest.current.paused = paused
    persist()
    if (!scheduled || view !== 'run') return
    const id = window.setTimeout(() => saveToServer.current(), AUTOSAVE_MS)
    return () => window.clearTimeout(id)
  }, [picks, persist, scheduled, view, paused])

  function forgetDraft() {
    if (key) clearDraft(key)
    setDraftEdits((n) => n + 1)
  }

  const requirement = activity.is_required ? 'Required' : 'Optional'
  const tries = summary ? pluralize(summary.count, 'attempt') : null
  const meta = held
    ? `Quiz · Submitted · results after evaluation · ${requirement}`
    : pending
      ? `Quiz · Written answers awaiting review · ${requirement}`
      : passed
        ? `Quiz · Passed · best ${percent(summary?.best_score ?? 1)} · ${requirement}`
        : exhausted
          ? `Quiz · Not passed · best ${percent(summary?.best_score ?? 0)} · all attempts used · ${requirement}`
          : summary
            ? [
                'Quiz',
                `Best ${percent(summary.best_score ?? 0)}`,
                attemptsLeft === null ? tries : `${pluralize(attemptsLeft, 'attempt')} left`,
                requirement,
              ].join(' · ')
            : [
                'Quiz',
                pluralize(questionCount, 'question'),
                plan ? describeSchedule(plan) : `Pass mark ${percent(passMark)}`,
                requirement,
              ]
                .filter(Boolean)
                .join(' · ')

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
    if (scheduled) return void openRun(false)
    setResult(null)
    setProblem(null)
    const draft = key ? loadDraft(key, treeQuestions.length) : null
    if (key && !draft) forgetDraft() // stale or no longer fits this quiz
    const answers = draft?.picks ?? blankAnswers(treeQuestions)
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

  /** Start a scheduled attempt, or carry on with the one in progress: the server hands out the
   * questions, the saved answers and the deadline. */
  async function openRun(resume: boolean) {
    setResult(null)
    setProblem(null)
    setBusy(true)
    try {
      let run: QuizRunPayload | undefined
      if (resume) run = await progressApi.run(activity.id)
      else run = (await progressApi.startActivity(activity.id, { attempt: true })).run
      if (!run) throw new Error('This quiz couldn’t be started. Refresh and try again.')
      const qs = parseQuestions({ questions: run.questions })
      const answers = qs.map((q, i) => run.answers[i] ?? (q.written ? '' : []))
      setRunQuestions(qs)
      setPicks(answers)
      latest.current.picks = answers
      onScreen.current = 0
      setStartStep(0)
      setTimer({
        deadline: run.deadline ? Date.parse(run.deadline) : null,
        offset: Date.parse(run.server_now) - Date.now(),
      })
      setPaused(Boolean(run.paused_at))
      if (examAttempt) away.reset()
      // A new opening: the server keeps what the earlier ones reported.
      page.current = newPageId()
      setView('run')
      void progress.refresh()
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t open the quiz.')
      void progress.refresh()
    } finally {
      setBusy(false)
    }
  }

  /** The countdown reached zero. Ask the server first: an admin may have given more time or
   * paused it (then carry on), or ended it. Only a deadline that has really passed submits. */
  async function timeIsUp() {
    try {
      const s = await progressApi.runState(activity.id)
      const later = s.deadline !== null && Date.parse(s.deadline) > Date.parse(s.server_now)
      if (s.state !== 'running' || later) return applyState(s)
    } catch {
      // Can't check: send it; the server refuses it if the time isn't up.
    }
    await submit(true)
  }

  async function submit(auto = false) {
    setBusy(true)
    setProblem(null)
    try {
      if (queuedSave.current !== null) window.clearTimeout(queuedSave.current)
      queuedSave.current = null
      const outcome = await progress.submitAttempt(activity.id, picks, sessionNow(), auto)
      if (outcome.questions) setRunQuestions(parseQuestions({ questions: outcome.questions }))
      setResult(outcome)
      forgetDraft()
      setTimer(null)
      setView('results')
      if (scheduled) void progress.refresh()
    } catch (err) {
      const body = (err instanceof ApiError ? err.body : null) as Record<string, unknown> | null
      if (body?.not_due === true && typeof body.deadline === 'string') {
        // More time was given: carry on with the deadline as it is now.
        const serverNow = typeof body.server_now === 'string' ? Date.parse(body.server_now) : Date.now()
        setTimer({ deadline: Date.parse(body.deadline), offset: serverNow - Date.now() })
        return
      }
      if (body?.quiz_paused === true && scheduled) {
        setStartStep(onScreen.current)
        void checkState()
        return
      }
      if (body?.paused === true) {
        setStartStep(onScreen.current)
        setPaused(true)
        return
      }
      setProblem(err instanceof Error ? err.message : 'Something went wrong. Please try again.')
      // Ended or withdrawn by an admin meanwhile: say so plainly.
      if (scheduled && err instanceof ApiError && err.status === 409) void checkState()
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
      if (report.latest.questions) {
        setRunQuestions(parseQuestions({ questions: report.latest.questions }))
      }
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
      setPicks(blankAnswers(treeQuestions))
      setView('closed')
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t reset the attempts.')
    }
  }

  const panel =
    view === 'run' && paused ? (
      <div role="status" className={styles.pausedNote}>
        <p>
          <strong>
            {pausedReason === 'hidden' ? 'This quiz is paused.' : 'Paused by an administrator.'}
          </strong>{' '}
          Your answers so far are saved.
        </p>
        <p>The quiz carries on, with the time you had left, as soon as it’s resumed.</p>
      </div>
    ) : view === 'run' ? (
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
          saveToServer.current()
        }}
        timed={
          scheduled && timer
            ? { deadline: timer.deadline, offset: timer.offset, onTimeUp: () => void timeIsUp() }
            : undefined
        }
      />
    ) : view === 'results' && result && result.held ? (
      <HeldResults result={result} questions={questions} noCopyPaste={noCopyPaste} />
    ) : view === 'results' && result ? (
      <QuizResults
        result={result}
        questions={questions}
        passMark={passMark}
        canTryAgain={canTryAgain && (!scheduled || open === 'open')}
        bestScore={summary?.best_score ?? result.score ?? 0}
        onTryAgain={start}
        noCopyPaste={noCopyPaste}
        partMarks={activity.config.part_marks === true}
      />
    ) : problem ? (
      <p role="alert" className={styles.problem}>
        {problem}
      </p>
    ) : null

  const hasAttempts = Boolean(summary)

  // An attempt still running when the page loads (after a reload, or coming back to the lesson):
  // go straight back into it, once, rather than leave the learner to find Continue while their
  // time runs. Close still closes it.
  const reopenRun = useRef(openRun)
  reopenRun.current = openRun
  const autoOpened = useRef(false)
  useEffect(() => {
    if (!scheduled || !canRecord || !inProgress || view !== 'closed' || autoOpened.current) return
    if (lockedByAdmin) return
    autoOpened.current = true
    void reopenRun.current(true)
  }, [scheduled, canRecord, inProgress, view, lockedByAdmin])

  // What the main button offers. A scheduled quiz: Continue while an attempt is in progress;
  // otherwise Start only inside its window (or an unlock), and a plain status outside it.
  let action: { label: string; onClick: () => void } | null = null
  let status: string | null = null
  if (lockedByAdmin) {
    if (inProgress) status = 'This quiz is paused'
  } else if (scheduled && plan) {
    if (preview) status = 'Questions are shown to learners when they start'
    else if (inProgress) action = { label: 'Continue quiz', onClick: () => void openRun(true) }
    else if ((canTryAgain || canRetake) && open === 'open')
      action = { label: hasAttempts ? 'Try again' : 'Start quiz', onClick: start }
    else if (canTryAgain && open === 'locked' && plan.opensAt !== null)
      status = `Opens ${formatWhen(plan.opensAt)}`
    else if (canTryAgain && open === 'closed') status = 'Closed'
  } else if (canTryAgain) {
    action = {
      label: hasDraft ? 'Continue quiz' : hasAttempts ? 'Try again' : 'Start quiz',
      onClick: start,
    }
  }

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
          {progress.canResetAttempts && hasAttempts && !lockedByAdmin && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              title="Clears your attempts so you can take this quiz again"
              onClick={() => void reset()}
            >
              Reset attempts
            </button>
          )}
          {scheduled && runInfo?.withdrawn && !inProgress && (
            <span className={styles.none}>Your last attempt was withdrawn and didn’t count</span>
          )}
          {status && <span className={styles.none}>{status}</span>}
          {action && (
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy || (!scheduled && treeQuestions.length === 0)}
              onClick={action.onClick}
            >
              {action.label}
            </button>
          )}
        </>
      )}
    </ActivityShell>
  )
}
