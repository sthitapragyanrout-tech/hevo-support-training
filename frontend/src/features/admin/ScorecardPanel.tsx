import type { Scorecard } from './adminApi'
import styles from './ScorecardPanel.module.css'

/** Points as they are: whole numbers plain, otherwise up to two decimals (12.5). */
const points = (n: number) => String(Number(n.toFixed(2)))

/** The learner's points: the course's own work, Debug Lab, and both added up. Never scaled:
 * 80 of 100 in the course and 150 of 200 in Debug Lab make 230 of 300. */
export function ScorecardPanel({ card }: { card: Scorecard }) {
  const { course, debug_lab: lab, total } = card
  return (
    <section className={styles.card} aria-label="Points scorecard">
      <div className={styles.tile}>
        <span className={styles.label}>Course</span>
        <span className={styles.value}>
          {points(course.earned)} <span className={styles.of}>/ {points(course.possible)}</span>
        </span>
        <span className={styles.sub}>
          {course.items === 0
            ? 'nothing scored yet'
            : `${course.items} scored item${course.items === 1 ? '' : 's'}`}
        </span>
      </div>
      <span className={styles.op} aria-hidden="true">
        +
      </span>
      <div className={styles.tile}>
        <span className={styles.label}>Debug Lab</span>
        <span className={styles.value}>
          {points(lab.earned)} <span className={styles.of}>/ {points(lab.possible)}</span>
        </span>
        <span className={styles.sub}>
          {lab.incidents === 0
            ? 'no incidents submitted yet'
            : `${lab.incidents} incident${lab.incidents === 1 ? '' : 's'} submitted`}
        </span>
      </div>
      <span className={styles.op} aria-hidden="true">
        =
      </span>
      <div className={`${styles.tile} ${styles.total}`}>
        <span className={styles.label}>Total</span>
        <span className={styles.value}>
          {points(total.earned)} <span className={styles.of}>/ {points(total.possible)}</span>
        </span>
        <span className={styles.percent}>
          {total.percent === null ? 'nothing scored yet' : `${total.percent}%`}
        </span>
      </div>
      <p className={styles.note}>
        Points as scored, added up: what they've scored so far out of what that work was worth.
      </p>
    </section>
  )
}
