import type { AttemptResult } from '../../../lib/api'
import styles from './QuizActivity.module.css'
import { copyGuard, type Question } from './quizTypes'

interface Props {
  result: AttemptResult
  questions: Question[]
  noCopyPaste: boolean
}

/** A scheduled quiz's results before they are published. First only that it was submitted;
 * once the quiz has closed, the questions and the learner's own answers, with no marks and no
 * correct answers (the server sends nothing more until an admin publishes the results). */
export function HeldResults({ result, questions, noCopyPaste }: Props) {
  const review = result.stage === 'review'
  return (
    <div
      className={`${styles.results} ${noCopyPaste ? styles.noCopy : ''}`}
      {...copyGuard(noCopyPaste)}
    >
      <div role="status" className={styles.result}>
        <p className={styles.verdict}>Submitted</p>
        <p className={styles.note}>
          {review
            ? 'Here are your answers. Marks and correct answers are shown once the results are published.'
            : 'Your results will be available after evaluation.'}
        </p>
      </div>
      {review && (
        <ol className={styles.questions} aria-label="Your answers">
          {questions.map((question, q) => {
            const answer = result.picks?.[q]
            return (
              <li key={q}>
                <p className={styles.prompt}>
                  <span className={styles.number}>{q + 1}.</span> {question.text}
                </p>
                {question.written ? (
                  <p className={styles.yourAnswer}>
                    {typeof answer === 'string' && answer.trim() ? answer : 'No answer'}
                  </p>
                ) : (
                  <ul className={styles.choices}>
                    {question.choices.map((choice, c) => {
                      const mine = Array.isArray(answer) && answer.includes(c)
                      return (
                        <li key={c} className={styles.choice} data-picked={mine || undefined}>
                          <span aria-hidden="true">{mine ? '●' : '○'}</span> <span>{choice}</span>
                          {mine && <span className="sr-only"> (your answer)</span>}
                        </li>
                      )
                    })}
                  </ul>
                )}
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}
