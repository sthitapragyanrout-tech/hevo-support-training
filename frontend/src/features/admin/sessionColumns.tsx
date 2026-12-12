import type { Column } from '../../components/DataTable'
import { sessionWhen, STATUS_TEXT, type LiveSessionRow } from './liveApi'
import styles from './people.module.css'

/** The columns of a list of live sessions; the course is left out on a course's own page. */
export function sessionColumns(withCourse: boolean): Column<LiveSessionRow>[] {
  return [
    {
      key: 'title',
      header: 'Session',
      render: (s) => (
        <span className={styles.person}>
          <strong>{s.title}</strong>
          {withCourse && <span className={styles.sub}>{s.course.title}</span>}
        </span>
      ),
    },
    { key: 'when', header: 'When', render: (s) => sessionWhen(s) },
    {
      key: 'trainer',
      header: 'Trainer',
      hideOnMobile: true,
      render: (s) => s.trainer?.name ?? '—',
    },
    {
      key: 'groups',
      header: 'For',
      hideOnMobile: true,
      render: (s) => (s.groups.length === 0 ? 'Everyone' : s.groups.map((g) => g.name).join(', ')),
    },
    { key: 'status', header: 'Status', render: (s) => STATUS_TEXT[s.status] },
  ]
}
