import { useState } from 'react'
import { Link } from 'react-router-dom'

import { Dialog } from '../../components/Dialog'
import styles from './CourseRoute.module.css'

/** Shown on a course page left open while its learner was moved to a newer version: says that
 * nothing more is saved here, and takes them to the same place in the version they are on.
 * It can be put aside (to copy something they typed), leaving a bar that says the same. */
export function CourseMovedNotice({ to }: { to: string }) {
  const [asked, setAsked] = useState(true)
  return (
    <>
      <div className={styles.moved} role="note">
        <span>This course has been updated. Nothing more is saved on this page.</span>
        <Link to={to} className="btn btn-primary btn-sm">
          Open the updated course
        </Link>
      </div>
      {asked && (
        <Dialog
          title="This course has been updated"
          onClose={() => setAsked(false)}
          actions={
            <>
              <button type="button" className="btn btn-ghost" onClick={() => setAsked(false)}>
                Stay on this page
              </button>
              <Link to={to} className="btn btn-primary">
                Open the updated course
              </Link>
            </>
          }
        >
          <p>
            You’ve been moved to the new version. This page is from the old one, so nothing more is
            saved here. Open the updated course to carry on.
          </p>
        </Dialog>
      )}
    </>
  )
}
