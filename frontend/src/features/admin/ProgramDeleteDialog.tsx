import { useState } from 'react'

import { Dialog } from '../../components/Dialog'
import { adminApi, type ProgramRow } from './adminApi'
import styles from './people.module.css'
import page from './enrollment.module.css'

interface Props {
  program: ProgramRow
  onClose: () => void
  onDone: (message: string) => void
}

export function ProgramDeleteDialog({ program, onClose, onDone }: Props) {
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function remove() {
    setBusy(true)
    setProblem(null)
    try {
      await adminApi.deleteProgram(program.id)
      onDone(`${program.name} is deleted.`)
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'We couldn’t delete it.')
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Delete ${program.name}?`}
      role="alertdialog"
      width={460}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={busy}
            onClick={() => void remove()}
          >
            {busy ? 'Deleting…' : 'Delete group'}
          </button>
        </>
      }
    >
      <div className={page.stack}>
        <p className={page.note}>
          This removes the group, its list of courses and any module settings it had. It can’t be
          undone. No one is in it, and nobody’s enrollment or progress is touched. To keep it but
          hide it, archive it instead.
        </p>
        {problem && (
          <p className={styles.problem} role="alert">
            {problem}
          </p>
        )}
      </div>
    </Dialog>
  )
}
