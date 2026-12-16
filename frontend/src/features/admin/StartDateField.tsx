import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  value: string
  onChange: (value: string) => void
}

/** When newly enrolled learners start: a weekly schedule counts their weeks from this day. */
export function StartDateField({ value, onChange }: Props) {
  return (
    <label className={styles.field}>
      <span>Start date (optional)</span>
      <input
        type="date"
        className="input"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <span className={page.note}>
        Leave it empty to start on the day they’re enrolled. A course with a weekly schedule opens
        its weeks counting from this day.
      </span>
    </label>
  )
}
