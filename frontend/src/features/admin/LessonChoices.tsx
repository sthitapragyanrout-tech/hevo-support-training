import type { ReactNode } from 'react'

import { plural } from './impact'
import page from './enrollment.module.css'

/** A module's lessons, folded away under it (nothing for a module of one lesson). Open from the start when one of them is off. */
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
  // A single lesson is the same choice as its module, so it is only shown when it is off.
  if (total === 0 || (total === 1 && !open)) return null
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
