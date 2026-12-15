import { Dialog } from '../../components/Dialog'
import type { EnrollmentRow } from './adminApi'
import page from './enrollment.module.css'

export type ManageAction = 'group' | 'sessions' | 'withdraw'

/** The less common things to do to one active enrollment, behind the ⋯ button (mentor, start
 * date, modules and moving to the newest version have their own icons in the row). Each choice opens
 * the same dialog it always did. A dialog rather than a drop-down, so a table that scrolls
 * sideways never cuts it off; opened from the page, not inside the row. */
export function ManagePanel({
  row,
  onChoose,
  onClose,
}: {
  row: EnrollmentRow
  onChoose: (action: ManageAction) => void
  onClose: () => void
}) {
  const actions: { key: ManageAction; label: string; hint: string }[] = [
    { key: 'group', label: 'Group', hint: 'The group they count under' },
    {
      key: 'sessions',
      label: 'Sessions',
      hint: 'Live sessions they’re left out of',
    },
    { key: 'withdraw', label: 'Withdraw', hint: 'Take them off this course' },
  ]
  return (
    <Dialog
      title={`Manage ${row.user.name}`}
      width={400}
      onClose={onClose}
      actions={
        <button type="button" className="btn" onClick={onClose}>
          Close
        </button>
      }
    >
      <p className={page.note}>
        On <strong>{row.course.title}</strong>, version {row.version.number}.
      </p>
      <ul className={page.menu}>
        {actions.map((a) => (
          <li key={a.key}>
            <button
              type="button"
              className={`${page.menuItem} ${a.key === 'withdraw' ? page.danger : ''}`}
              onClick={() => onChoose(a.key)}
            >
              <strong>{a.label}</strong>
              <span className={page.menuHint}>{a.hint}</span>
            </button>
          </li>
        ))}
      </ul>
    </Dialog>
  )
}
