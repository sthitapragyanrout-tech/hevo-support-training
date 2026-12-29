import type { ReactNode } from 'react'

import { plural } from './impact'
import page from './enrollment.module.css'

/** A module's lessons, folded away under it. Open from the start when one of them is off. */
export function LessonChoices({
  module,
  total,
  off,
  open = off > 0,
  children,
}: {
  module: string
  total: number
  /** How many are off, for the summary line. */
  off: number
  open?: boolean
  children: ReactNode
}) {
  if (total === 0) return null
  return (
    <details className={page.lessonChoices} open={open || undefined}>
      <summary aria-label={`Lessons in ${module}`}>
        {plural(total, 'lesson', 'lessons')}
        {off > 0 && ` · ${off} off`}
      </summary>
      {children}
    </details>
  )
}
