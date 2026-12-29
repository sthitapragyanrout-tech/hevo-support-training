import type { ImpactPreview } from './adminApi'
import { plural, workText } from './impact'
import page from './enrollment.module.css'

/** Who gains, loses or keeps a module or lesson until their ticket ends. */
export function ImpactLists({ preview }: { preview: ImpactPreview }) {
  const losing = preview.losing ?? []
  const gaining = preview.gaining ?? []
  const held = preview.held ?? []
  const nobody = losing.length + gaining.length + held.length === 0
  return (
    <div className={page.stack}>
      {nobody && <p className={page.note}>Nobody’s modules or lessons change.</p>}
      {losing.length > 0 && (
        <section aria-label="Lose modules">
          <h3 className={page.subhead}>
            {plural(losing.length, 'person loses', 'people lose')} a module or lesson
          </h3>
          <ul className={page.list}>
            {losing.map((p) => (
              <li key={p.enrollment_id}>
                <strong>{p.name}</strong>: {p.modules.join(', ')}. {workText(p.work)}.
              </li>
            ))}
          </ul>
          <p className={page.note}>
            Their work there is kept and comes back if they get it again.
          </p>
        </section>
      )}
      {gaining.length > 0 && (
        <section aria-label="Gain modules">
          <h3 className={page.subhead}>
            {plural(gaining.length, 'person gains', 'people gain')} a module or lesson
          </h3>
          <ul className={page.list}>
            {gaining.map((p) => (
              <li key={p.enrollment_id}>
                <strong>{p.name}</strong>: {p.modules.join(', ')}
              </li>
            ))}
          </ul>
        </section>
      )}
      {held.length > 0 && (
        <section aria-label="Kept until their ticket ends">
          <h3 className={page.subhead}>Kept until their practice ticket ends</h3>
          <ul className={page.list}>
            {held.map((p) => (
              <li key={p.enrollment_id}>
                <strong>{p.name}</strong>: {p.modules.join(', ')} (ticket open in{' '}
                {p.tickets.join(', ')})
              </li>
            ))}
          </ul>
          <p className={page.note}>
            They can finish that ticket but can’t start anything new there. It goes when the ticket
            ends.
          </p>
        </section>
      )}
      {(preview.keep_own_setting ?? 0) > 0 && (
        <p className={page.note}>
          {plural(preview.keep_own_setting ?? 0, 'person keeps', 'people keep')} their own setting
          for these.
        </p>
      )}
    </div>
  )
}
