import { useEffect, useRef, useState } from 'react'

import type { Answer } from '../../../lib/api'
import { pluralize } from '../treeUtils'
import styles from './QuizActivity.module.css'
import { formatLeft } from './quizSchedule'
import { isAnswered, MAX_WRITTEN_CHARS, type Question, copyGuard } from './quizTypes'

interface Props {
  activityId: number
  questions: Question[]
  picks: Answer[]
  onPick: (question: number, choice: number, multiple: boolean) => void
  /** Typing in a written question. */
  onWrite: (question: number, text: string) => void
  /** Sends the answers; the parent shows the result. */
  onSubmit: () => void
  busy: boolean
  canRecord: boolean
  preview: boolean
  problem: string | null
  /** Copy, cut, paste and drop are turned off, and the learner is told so. */
  noCopyPaste?: boolean
  /** Told which question (0-based) is on screen whenever it changes. */
  onStep?: (step: number) => void
  /** Where to open (0-based): a saved draft carries on from its question. */
  initialStep?: number
  /** A scheduled quiz's attempt: questions may be skipped or left blank, and when there is a
   * deadline a countdown shows and `onTimeUp` fires once it reaches zero. `offset` is the server's
   * clock minus this device's, so the countdown is right whatever the device says. */
  timed?: { deadline: number | null; offset: number; onTimeUp: () => void }
}

/** One question at a time: answer, Next, … then Submit on the last one.
 * Going Back keeps every answer. */
export function QuizRun({
  activityId,
  questions,
  picks,
  onPick,
  onWrite,
  onSubmit,
  busy,
  canRecord,
  preview,
  problem,
  noCopyPaste = false,
  onStep,
  initialStep = 0,
  timed,
}: Props) {
  const [step, setStep] = useState(() => Math.min(Math.max(initialStep, 0), questions.length - 1))
  const promptRef = useRef<HTMLLegendElement>(null)
  const moved = useRef(false)

  // Only when the question changes: the parent passes a new `onStep` on every render, and calling
  // it then sent a save to the server on every keystroke.
  const stepped = useRef(onStep)
  useEffect(() => {
    stepped.current = onStep
  })
  useEffect(() => {
    stepped.current?.(step)
  }, [step])

  // After Next/Back, bring the new question to a screen-reader's attention.
  useEffect(() => {
    if (moved.current) promptRef.current?.focus()
    moved.current = true
  }, [step])

  const question = questions[step]
  const last = step === questions.length - 1
  const answered = isAnswered(picks[step])
  const everyAnswered = picks.every(isAnswered)
  const mine = Array.isArray(picks[step]) ? (picks[step] as number[]) : []
  const text = typeof picks[step] === 'string' ? (picks[step] as string) : ''
  const hasWritten = questions.some((q) => q.written)
  const partialOk = timed !== undefined

  return (
    <div
      className={`${styles.run} ${noCopyPaste ? styles.noCopy : ''}`}
      {...copyGuard(noCopyPaste)}
    >
      {timed && timed.deadline !== null && (
        <Countdown deadline={timed.deadline} offset={timed.offset} onTimeUp={timed.onTimeUp} />
      )}
      <p className={styles.step}>
        Question {step + 1} of {questions.length}
        <span className={styles.track} aria-hidden="true">
          <span
            className={styles.trackFill}
            style={{ width: `${((step + 1) / questions.length) * 100}%` }}
          />
        </span>
      </p>
      {noCopyPaste && <p className={styles.hint}>Copy and paste are turned off for this quiz.</p>}

      <fieldset className={styles.question} disabled={busy}>
        <legend ref={promptRef} tabIndex={-1} className={styles.prompt}>
          {question.text}
        </legend>
        {question.written ? (
          <>
            <p className={styles.hint}>
              Write your answer. A mentor or trainer will mark it
              {question.maxMarks > 1 ? ` (worth ${question.maxMarks} marks)` : ''}.
            </p>
            <textarea
              className={`input ${styles.written}`}
              aria-label={`Your answer to question ${step + 1}`}
              value={text}
              maxLength={MAX_WRITTEN_CHARS}
              rows={7}
              onChange={(e) => onWrite(step, e.target.value)}
            />
            <p className={styles.counter}>
              {text.length.toLocaleString()} of {MAX_WRITTEN_CHARS.toLocaleString()} characters
            </p>
          </>
        ) : (
          <>
            {question.multiple && <p className={styles.hint}>Select all that apply.</p>}
            <ul className={styles.choices}>
              {question.choices.map((choice, c) => (
                <li key={c}>
                  <label className={styles.choice} data-picked={mine.includes(c) || undefined}>
                    <input
                      type={question.multiple ? 'checkbox' : 'radio'}
                      name={`quiz-${activityId}-${step}`}
                      checked={mine.includes(c)}
                      onChange={() => onPick(step, c, question.multiple)}
                    />
                    <span>{choice}</span>
                  </label>
                </li>
              ))}
            </ul>
          </>
        )}
      </fieldset>

      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}

      <div className={styles.footer}>
        {step > 0 && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={busy}
            onClick={() => setStep(step - 1)}
          >
            Back
          </button>
        )}
        {last ? (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={(!everyAnswered && !partialOk) || busy || !canRecord}
            onClick={onSubmit}
          >
            Submit answers
          </button>
        ) : (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!answered && !partialOk}
            onClick={() => setStep(step + 1)}
          >
            Next
          </button>
        )}
        {preview && last && (
          <span className={styles.progress}>Answers aren’t scored in preview.</span>
        )}
        {!preview && last && everyAnswered && hasWritten && (
          <span className={styles.progress}>
            Your written answers are marked by a person, so your final score comes later.
          </span>
        )}
        {!preview && last && !everyAnswered && (
          <span className={styles.progress}>
            {pluralize(picks.filter((p) => !isAnswered(p)).length, 'question')} left unanswered
          </span>
        )}
      </div>
    </div>
  )
}

/** Time left on a scheduled attempt. Says so out loud at 5 minutes and at 1 minute, and calls
 * `onTimeUp` once when it reaches zero, again only if the deadline moves (the server finalises it
 * anyway if this tab is gone). */
function Countdown({
  deadline,
  offset,
  onTimeUp,
}: {
  deadline: number
  offset: number
  onTimeUp: () => void
}) {
  const left = () => deadline - (Date.now() + offset)
  const [ms, setMs] = useState(left)
  const fired = useRef(false)
  const timeUp = useRef(onTimeUp)
  useEffect(() => {
    timeUp.current = onTimeUp
  })
  useEffect(() => {
    // A new deadline (more time given) arms it again.
    fired.current = false
    const tick = () => {
      const remaining = deadline - (Date.now() + offset)
      setMs(remaining)
      if (remaining <= 0 && !fired.current) {
        fired.current = true
        timeUp.current()
      }
    }
    tick()
    const id = window.setInterval(tick, 1000)
    return () => window.clearInterval(id)
  }, [deadline, offset])
  const minutes = ms / 60000
  const warning =
    ms <= 0
      ? 'Time is up. Submitting your answers…'
      : minutes <= 1
        ? 'Less than a minute left.'
        : minutes <= 5
          ? 'Less than 5 minutes left.'
          : null
  return (
    <div className={`${styles.timer} ${minutes <= 5 ? styles.timerLow : ''}`}>
      <span>
        Time left <strong>{formatLeft(ms)}</strong>
      </span>
      <span role="status" aria-live="polite" className={styles.timerNote}>
        {warning}
      </span>
    </div>
  )
}
