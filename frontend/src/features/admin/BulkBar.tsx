import page from './enrollment.module.css'

/** Shown while rows are ticked: what can be done to all of them at once. */
export function BulkBar({
  count,
  onMentor,
  onStartDate,
  onModules,
  onMove,
  oneCourse,
  onClear,
}: {
  count: number
  onMentor: () => void
  onStartDate: () => void
  onModules: () => void
  onMove: () => void
  /** Modules can be changed together only for people on one course. */
  oneCourse: boolean
  onClear: () => void
}) {
  return (
    <div className={page.bulkBar} role="region" aria-label="Selected enrollments">
      <strong aria-live="polite">{count} selected</strong>
      <button type="button" className="btn btn-sm" onClick={onMentor}>
        Mentor
      </button>
      <button type="button" className="btn btn-sm" onClick={onStartDate}>
        Start date
      </button>
      <button
        type="button"
        className="btn btn-sm"
        onClick={onModules}
        disabled={!oneCourse}
        aria-describedby={oneCourse ? undefined : 'bulk-modules-why'}
      >
        Modules
      </button>
      <button type="button" className="btn btn-sm" onClick={onMove}>
        Move to newest
      </button>
      {!oneCourse && (
        <span id="bulk-modules-why" className={page.muted}>
          Modules can be changed together only for one course
        </span>
      )}
      <button type="button" className="btn btn-ghost btn-sm" onClick={onClear}>
        Clear
      </button>
    </div>
  )
}
