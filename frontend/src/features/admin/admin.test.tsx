import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { mockApi, page, renderAt, type Handler } from './testHelpers'

const VIEW = 'progress.view_results'
const MANAGE = 'progress.manage_attempts'
const AUDIT = 'audit.view_audit'

afterEach(() => vi.unstubAllGlobals())


const LEARNERS = [
  {
    id: 11,
    name: 'Ann Ames',
    email: 'ann@example.com',
    employee_id: null,
    lessons_completed: 2,
    quiz_attempts: 3,
    last_activity: '2026-10-20T10:00:00Z',
  },
  {
    id: 12,
    name: 'bob@example.com',
    email: 'bob@example.com',
    employee_id: 'E12',
    lessons_completed: 0,
    quiz_attempts: 2,
    last_activity: null,
  },
]

const COURSES = { results: [{ id: 1, title: 'CX Onboarding' }, { id: 2, title: 'Escalations' }] }

const DETAIL = {
  id: 11,
  name: 'Ann Ames',
  email: 'ann@example.com',
  employee_id: null,
  courses: [
    {
      course_id: 1,
      version_id: 10,
      title: 'CX Onboarding',
      version: 1,
      state: 'published',
      lessons_total: 3,
      lessons_completed: 2,
      activities: [
        {
          id: 5,
          title: 'Read the docs',
          type: 'reading',
          lesson: 'Pipelines',
          lesson_id: 201,
          required: true,
          state: 'completed',
          scored: false,
          best_score: null,
          attempts: [],
          max_attempts: 3,
        },
        {
          id: 6,
          title: 'Sources quiz',
          type: 'mcq',
          lesson: 'Pipelines',
          lesson_id: 201,
          required: true,
          state: 'exhausted',
          scored: true,
          best_score: 0.5,
          max_attempts: 2,
          attempts: [
            { number: 1, score: 0, correct: 0, total: 2, passed: false, submitted_at: '2026-10-20T10:00:00Z' },
            { number: 2, score: 0.5, correct: 1, total: 2, passed: false, submitted_at: '2026-10-21T10:00:00Z', review_id: 77 },
          ],
        },
      ],
    },
  ],
}

const ENROLLED = {
  course_id: 1,
  version_id: 10,
  enrollment_id: 31,
  version: 1,
  title: 'CX Onboarding',
  group: { id: 5, name: 'L1' },
  lessons_total: 3,
  lessons_done: 2,
  lessons_awaiting_review: 0,
  started: true,
  required_lessons_left: 1,
  next_lesson: null,
  quiz_score: 0.5,
  modules: [
    {
      id: 101,
      title: 'Pipelines',
      lessons_total: 3,
      lessons_done: 2,
      lessons_awaiting_review: 0,
      state: 'in_progress',
      next_lesson: null,
      lessons: [
        { id: 201, title: 'Pipelines', required: true, state: 'done' },
        { id: 202, title: 'Wrap-up', required: true, state: 'not_started' },
      ],
    },
  ],
  quizzes: [
    {
      activity_id: 6,
      lesson_id: 201,
      lesson_title: 'Pipelines',
      title: 'Sources quiz',
      required: true,
      status: 'not_passed',
      attempts_used: 2,
      max_attempts: 2,
      best: 0.5,
      latest: 0.5,
    },
  ],
  practice: [],
  rated: [
    {
      activity_id: 8,
      lesson_id: 201,
      lesson_title: 'Pipelines',
      title: 'Reply to a customer',
      required: true,
      status: 'passed',
      revisions: 1,
      last_score: 4.25,
      due_at: null,
      overdue: false,
      feedback: 'Clear and kind.',
      rated_at: '2026-10-21T10:00:00Z',
    },
  ],
  certification: { enabled: false, certificate: null },
}

Object.assign(DETAIL, { enrolled: [ENROLLED], certificates: [] })

const ROWS = [
  {
    enrollment_id: 31,
    user_id: 11,
    name: 'Ann Ames',
    email: 'ann@example.com',
    employee_id: 'E11',
    course: { id: 1, title: 'CX Onboarding' },
    group: { id: 5, name: 'L1' },
    lessons_done: 2,
    lessons_total: 3,
    started: true,
    progress: 2 / 3,
    quiz_score: 0.5,
    course_score: 0.62,
    points: {
      course: { earned: 80, possible: 100, items: 4 },
      debug_lab: { earned: 150, possible: 200, incidents: 9 },
      total: { earned: 230, possible: 300, percent: 76.7 },
    },
    total_percent: 76.7,
    certificate_on: true,
    threshold: 70,
    certificate: null,
    last_activity: '2026-10-20T10:00:00Z',
  },
  {
    enrollment_id: 32,
    user_id: 12,
    name: 'bob@example.com',
    email: 'bob@example.com',
    employee_id: null,
    course: { id: 1, title: 'CX Onboarding' },
    group: null,
    lessons_done: 3,
    lessons_total: 3,
    started: true,
    progress: 1,
    quiz_score: null,
    course_score: null,
    points: {
      course: { earned: 0, possible: 0, items: 0 },
      debug_lab: { earned: 0, possible: 0, incidents: 0 },
      total: { earned: 0, possible: 0, percent: null },
    },
    total_percent: null,
    certificate_on: false,
    threshold: null,
    certificate: { id: 9, code: 'ABCDEFGHJK', issued_at: '2026-10-21T10:00:00Z', score: 0.9 },
    last_activity: null,
  },
]

const dashboard = (rows: object[] = ROWS, extra: object = {}) => ({
  ...page(rows),
  totals: { learners: rows.length, enrollments: rows.length, certificates: 1, courses: 1 },
  groups: [{ id: 5, name: 'L1' }],
  ...extra,
})

describe('Console entry', () => {
  it('shows the Admin link only to people who may use it', async () => {
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/': page(LEARNERS),
      'GET /api/v1/admin/results/courses/': COURSES,
      'GET /api/v1/catalog/courses/': [],
    })
    renderAt('/')
    expect(await screen.findByRole('link', { name: 'Admin' })).toHaveAttribute('href', '/admin')
  })

  it('hides it from a learner, who is told they have no access if they type the URL', async () => {
    mockApi([], { 'GET /api/v1/catalog/courses/': [] })
    renderAt('/')
    await screen.findByText('My courses', { selector: 'h1' }).catch(() => null)
    expect(screen.queryByRole('link', { name: 'Admin' })).not.toBeInTheDocument()

    mockApi([], {})
    renderAt('/admin/results/learners')
    expect(await screen.findByText('You don’t have access to this area')).toBeInTheDocument()
  })

  it('opens the first screen the person may use, and lists only those in the rail', async () => {
    mockApi([AUDIT], { 'GET /api/v1/admin/audit/': page([]), 'GET /api/v1/admin/audit/actions/': { results: [] } })
    renderAt('/admin')
    const rail = await screen.findByRole('navigation', { name: 'Admin sections' })
    expect(within(rail).getByRole('link', { name: 'Audit log' })).toBeInTheDocument()
    expect(within(rail).queryByRole('link', { name: 'Learners' })).not.toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Audit log' })).toBeInTheDocument()
  })

  it('does not let someone with only results access open the audit log', async () => {
    mockApi([VIEW], {})
    renderAt('/admin/audit')
    expect(await screen.findByText('You don’t have access to this area')).toBeInTheDocument()
  })

  it('offers the emergency back-office only to superusers', async () => {
    mockApi([], { 'GET /api/v1/catalog/courses/': [] }, { is_superuser: true })
    renderAt('/')
    fireEvent.click(await screen.findByRole('button', { name: 'Account menu' }))
    expect(await screen.findByRole('link', { name: /Emergency back-office/ })).toHaveAttribute(
      'href',
      '/django-admin/',
    )
  })

  it('does not offer it to a trainer or an admin who is not a superuser', async () => {
    mockApi([VIEW, 'accounts.manage_users'], { 'GET /api/v1/catalog/courses/': [] })
    renderAt('/')
    fireEvent.click(await screen.findByRole('button', { name: 'Account menu' }))
    expect(screen.queryByRole('link', { name: /back-office/i })).not.toBeInTheDocument()
  })
})

describe('Dashboard', () => {
  const routes = (handler?: Handler) => ({
    'GET /api/v1/admin/results/courses/': COURSES,
    'GET /api/v1/admin/results/dashboard/': handler ?? (() => ({ body: dashboard() })),
  })

  it('is the first item under Results, and the old Learners list is gone from the rail', async () => {
    mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    const rail = await screen.findByRole('navigation', { name: 'Admin sections' })
    const items = within(rail).getAllByRole('link').map((a) => a.textContent)
    expect(items.slice(0, 2)).toEqual(['Dashboard', 'Quizzes'])
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
  })

  it('links trainers to Debug Lab’s trainer view, in the rail and on the dashboard', async () => {
    const url = '/api/v1/debug-lab/launch/?as=trainer'
    mockApi([VIEW], routes(), { debug_lab_url: url })
    renderAt('/admin/results/dashboard')
    const rail = await screen.findByRole('navigation', { name: 'Admin sections' })
    const trainer = within(rail).getByRole('link', { name: /Admin view/ })
    expect(trainer).toHaveAttribute('href', url)
    expect(trainer).toHaveAttribute('target', '_blank')
    expect(screen.getByRole('link', { name: /Open Debug Lab/ })).toHaveAttribute('href', url)
  })

  it('shows no Debug Lab links when Debug Lab is not switched on', async () => {
    mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    await screen.findByRole('heading', { name: 'Dashboard' })
    expect(screen.queryByRole('link', { name: /Admin view|Open Debug Lab/ })).not.toBeInTheDocument()
  })

  it('is where the Admin landing page and the old Learners link now go', async () => {
    mockApi([VIEW], routes())
    renderAt('/admin')
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
    mockApi([VIEW], routes())
    renderAt('/admin/results/learners')
    expect(await screen.findByRole('heading', { name: 'Dashboard' })).toBeInTheDocument()
  })

  it('is not in the rail, and cannot be opened, without the right to see results', async () => {
    mockApi([AUDIT], { 'GET /api/v1/admin/audit/': page([]), 'GET /api/v1/admin/audit/actions/': { results: [] } })
    renderAt('/admin/results/dashboard')
    expect(await screen.findByText('You don’t have access to this area')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Dashboard' })).not.toBeInTheDocument()
  })

  it('lists name, emp id, course, group, progress and scores, each row opening the person', async () => {
    mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    const link = await screen.findByRole('link', { name: /Ann Ames/ })
    expect(link).toHaveAttribute('href', '/admin/results/learners/11?course=1')
    const ann = link.closest('tr')!
    for (const text of ['E11', 'CX Onboarding', 'L1', '2 of 3', '50%', '62%', 'pass mark 70%']) {
      expect(ann).toHaveTextContent(text)
    }
    expect(within(ann).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '2')
    const bob = screen.getByRole('link', { name: /bob@example.com/ }).closest('tr')!
    expect(bob).toHaveTextContent('Earned')
    expect(bob).toHaveTextContent('Not set up')
    const totals = screen.getByText('Certificates earned').closest('div')!
    expect(totals).toHaveTextContent('1')
  })

  it('shows course and Debug Lab points and their total, as points, sortable by total', async () => {
    const calls = mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    const ann = (await screen.findByRole('link', { name: /Ann Ames/ })).closest('tr')!
    // Never scaled: 80 of 100 and 150 of 200 add up to 230 of 300.
    for (const text of ['Course 80 / 100', 'Debug Lab 150 / 200', '76.7%', '230 / 300']) {
      expect(ann).toHaveTextContent(text)
    }
    const bob = screen.getByRole('link', { name: /bob@example.com/ }).closest('tr')!
    expect(bob).toHaveTextContent('Course 0 / 0')
    fireEvent.click(screen.getByRole('button', { name: 'Total' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === 'total')).toBe(true))
  })

  it('says "Not started" for someone with nothing done, with no empty bar', async () => {
    mockApi(
      [VIEW],
      routes(() => ({
        body: dashboard([{ ...ROWS[0], lessons_done: 0, progress: 0, started: false }]),
      })),
    )
    renderAt('/admin/results/dashboard')
    const row = (await screen.findByRole('link', { name: /Ann Ames/ })).closest('tr')!
    expect(row).toHaveTextContent('Not started · 3 lessons')
    expect(within(row).queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('shows someone who has begun but finished no lesson as 0 of N, not "Not started"', async () => {
    mockApi(
      [VIEW],
      routes(() => ({
        body: dashboard([{ ...ROWS[0], lessons_done: 0, progress: 0, started: true }]),
      })),
    )
    renderAt('/admin/results/dashboard')
    const row = (await screen.findByRole('link', { name: /Ann Ames/ })).closest('tr')!
    expect(row).not.toHaveTextContent('Not started')
    expect(row).toHaveTextContent('0 of 3')
  })

  it('sorts by progress and quiz score from the column headers', async () => {
    const calls = mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    await screen.findByRole('link', { name: /Ann Ames/ })
    fireEvent.click(screen.getByRole('button', { name: 'Progress' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === 'progress')).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Progress' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === '-progress')).toBe(true))
    fireEvent.click(screen.getByRole('button', { name: 'Quiz score' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === 'quiz')).toBe(true))
  })

  it('sorts from a "Sort by" menu too, and every sortable header shows it can be clicked', async () => {
    const calls = mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    await screen.findByRole('link', { name: /Ann Ames/ })
    const menu = screen.getByLabelText('Sort by') as HTMLSelectElement
    expect(menu.value).toBe('name')
    fireEvent.change(menu, { target: { value: '-quiz' } })
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === '-quiz')).toBe(true))
    // A header click and the menu are one setting.
    fireEvent.click(screen.getByRole('button', { name: 'Group' }))
    await waitFor(() => expect(calls.some((c) => c.query.get('ordering') === 'group')).toBe(true))
    expect(menu.value).toBe('group')
    expect(menu).toHaveTextContent('Sort: Group, ascending')
    for (const name of ['Employee', 'Progress', 'Quiz score', 'Course score']) {
      const button = screen.getByRole('button', { name })
      expect(button).toHaveAttribute('title', `Sort by ${name.toLowerCase()}`)
      expect(button.querySelector('svg')).not.toBeNull()
    }
  })

  it('filters by search, course, group and certificate, and the export follows the filters', async () => {
    const calls = mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    await screen.findByRole('link', { name: /Ann Ames/ })
    fireEvent.change(screen.getByLabelText('Search people'), { target: { value: 'ames' } })
    await waitFor(() => expect(calls.some((c) => c.query.get('search') === 'ames')).toBe(true))
    await screen.findByRole('option', { name: 'Escalations' })
    fireEvent.change(screen.getByLabelText('Course'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Group'), { target: { value: '5' } })
    fireEvent.change(screen.getByLabelText('Certificate'), { target: { value: 'yes' } })
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.query.get('course') === '2' &&
            c.query.get('group') === '5' &&
            c.query.get('certified') === 'yes',
        ),
      ).toBe(true),
    )
    const href = screen.getByRole('link', { name: 'Export this list' }).getAttribute('href')!
    const query = new URLSearchParams(href.split('?')[1])
    expect(query.get('export')).toBe('csv')
    expect(query.get('group')).toBe('5')
    expect(screen.getByRole('link', { name: 'Export every attempt' })).toHaveAttribute(
      'href',
      '/api/v1/admin/results/export/?course=2',
    )
  })

  it('offers "No group" as a filter', async () => {
    const calls = mockApi([VIEW], routes())
    renderAt('/admin/results/dashboard')
    await screen.findByRole('option', { name: 'L1' })
    fireEvent.change(screen.getByLabelText('Group'), { target: { value: 'none' } })
    await waitFor(() => expect(calls.some((c) => c.query.get('group') === 'none')).toBe(true))
  })

  it('says so when nobody is enrolled, and when nothing matches', async () => {
    mockApi([VIEW], routes(() => ({ body: dashboard([]) })))
    renderAt('/admin/results/dashboard')
    expect(await screen.findByText('Nobody is enrolled on a course yet.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Search people'), { target: { value: 'zzz' } })
    expect(await screen.findByText('Nobody matches.')).toBeInTheDocument()
  })

  it('shows a retry when the list cannot load', async () => {
    mockApi([VIEW], routes(() => ({ status: 500, body: { detail: 'Boom.' } })))
    renderAt('/admin/results/dashboard')
    expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t load the dashboard')
  })
})

describe('Learner detail', () => {
  const base = {
    'GET /api/v1/admin/results/learners/11/': { body: DETAIL },
  }

  it('shows each course, lessons done, every activity and each attempt’s score', async () => {
    mockApi([VIEW], base)
    renderAt('/admin/results/learners/11')
    expect(await screen.findByRole('heading', { name: 'Ann Ames' })).toBeInTheDocument()
    const course = screen.getByRole('region', { name: 'CX Onboarding' })
    expect(within(course).getByText('2 of 3 lessons')).toBeInTheDocument()
    expect(screen.getByText(/Group L1/)).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Modules in CX Onboarding' })).toHaveTextContent(
      '2 of 3 lessons done',
    )
    expect(screen.getByText('Read')).toBeInTheDocument() // the reading, completed
    expect(screen.getAllByText('Not passed').length).toBeGreaterThan(0)
    expect(screen.getByText('Best 50%')).toBeInTheDocument()
    expect(screen.getByText('2 of 2 attempts')).toBeInTheDocument()
    const attempts = screen.getByRole('list', { name: 'Attempts at Sources quiz' })
    expect(within(attempts).getAllByRole('listitem')).toHaveLength(2)
    expect(attempts).toHaveTextContent('0%')
    expect(attempts).toHaveTextContent('50%')
    // Only the attempt a mentor marked opens its per-question marks.
    expect(within(attempts).getAllByRole('link', { name: /View breakdown/ })).toHaveLength(1)
    expect(
      within(attempts).getByRole('link', { name: 'View breakdown of attempt 2 at Sources quiz' }),
    ).toHaveAttribute('href', '/admin/ratings/quiz/77')
  })

  it('shows the points scorecard: course + Debug Lab = total, as points', async () => {
    const enrolled = {
      ...ENROLLED,
      scorecard: {
        course: { earned: 80, possible: 100, items: 4 },
        debug_lab: { earned: 150, possible: 200, incidents: 9 },
        total: { earned: 230, possible: 300, percent: 76.7 },
      },
    }
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/11/': { body: { ...DETAIL, enrolled: [enrolled] } },
    })
    renderAt('/admin/results/learners/11')
    const card = await screen.findByRole('region', { name: 'Points scorecard' })
    const text = card.textContent?.replace(/\s+/g, ' ')
    for (const part of ['80 / 100', '150 / 200', '230 / 300', '76.7%', '4 scored items', '9 incidents']) {
      expect(text).toContain(part)
    }
  })

  it('shows work in a switched-off module apart, as a record with no actions', async () => {
    const quiz = DETAIL.courses[0].activities[1]
    const detail = {
      ...DETAIL,
      courses: [
        {
          ...DETAIL.courses[0],
          switched_off: [
            {
              ...quiz,
              id: 901,
              title: 'DBMS Assessment, Set A',
              module: 'DBMS Assessment: Set A',
              schedule: { opens_at: null, closes_at: null, time_limit_minutes: 60 },
              run: null,
              attempts: [{ ...quiz.attempts[0], number: 1, score: 0.57 }],
            },
          ],
        },
      ],
    }
    mockApi([VIEW, 'progress.manage_attempts', 'progress.manage_exams'], {
      'GET /api/v1/admin/results/learners/11/': { body: detail },
    })
    renderAt('/admin/results/learners/11')
    const section = await screen.findByRole('region', { name: 'Switched-off modules and lessons' })
    expect(section).toHaveTextContent('DBMS Assessment: Set A')
    expect(section).toHaveTextContent('doesn’t count towards this course’s progress or scores')
    const attempts = within(section).getByRole('list', {
      name: 'Attempts at DBMS Assessment, Set A',
    })
    expect(attempts).toHaveTextContent('57%')
    // A record only: no reset, unlock or extra time on it.
    expect(within(section).queryByRole('button')).not.toBeInTheDocument()
  })

  it('has no switched-off section when nothing was switched off', async () => {
    mockApi([VIEW], { 'GET /api/v1/admin/results/learners/11/': { body: DETAIL } })
    renderAt('/admin/results/learners/11')
    await screen.findByRole('list', { name: 'Attempts at Sources quiz' })
    expect(screen.queryByRole('region', { name: 'Switched-off modules and lessons' })).not.toBeInTheDocument()
  })

  it('shows how often the learner left an exam-mode quiz when the API sends it', async () => {
    const quiz = DETAIL.courses[0].activities[1]
    const detail = {
      ...DETAIL,
      courses: [
        {
          ...DETAIL.courses[0],
          activities: [
            DETAIL.courses[0].activities[0],
            {
              ...quiz,
              attempts: [
                {
                  ...quiz.attempts[0],
                  integrity: {
                    left_count: 3,
                    away_seconds: 150,
                    tab_switches: 2,
                    window_switches: 1,
                    trips: [
                      { kind: 'tab', seconds: 70, question: 13 },
                      { kind: 'tab', seconds: 70, question: 12 },
                      { kind: 'window', seconds: 10, question: 12 },
                    ],
                  },
                },
                {
                  ...quiz.attempts[1],
                  integrity: {
                    left_count: 0,
                    away_seconds: 0,
                    tab_switches: 0,
                    window_switches: 0,
                    trips: [],
                    reopens: 4,
                  },
                },
              ],
              awaiting_integrity: {
                number: 3,
                left_count: null,
                away_seconds: null,
                tab_switches: null,
                window_switches: null,
                trips: [],
              },
            },
          ],
        },
      ],
    }
    mockApi([VIEW], { 'GET /api/v1/admin/results/learners/11/': { body: detail } })
    renderAt('/admin/results/learners/11')
    expect(
      await screen.findByText(
        'Attempt 1: switched tab 2 times · clicked into another window once · 2 min 30 s away · while on Q12, Q13',
      ),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Attempt 2: didn’t leave the quiz · reopened the quiz 4 times'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Attempt 3 (awaiting review): leaving the quiz not reported'),
    ).toBeInTheDocument()
  })

  function scheduledDetail() {
    const quiz = DETAIL.courses[0].activities[1]
    return {
      ...DETAIL,
      courses: [
        {
          ...DETAIL.courses[0],
          activities: [
            DETAIL.courses[0].activities[0],
            {
              ...quiz,
              schedule: {
                opens_at: '2026-12-12T04:30:00Z',
                closes_at: '2026-12-12T06:00:00Z',
                time_limit_minutes: 60,
              },
              run: {
                in_progress: true,
                started_at: '2026-12-12T04:35:00Z',
                deadline: '2026-12-12T05:35:00Z',
                saved_at: '2026-12-12T05:00:00Z',
                unlocked_until: null,
              },
            },
          ],
        },
      ],
    }
  }

  it('shows a scheduled attempt in plain words and links to the quiz page to manage it', async () => {
    mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/learners/11/': { body: scheduledDetail() },
    })
    renderAt('/admin/results/learners/11')
    expect(await screen.findByText(/^Taking it now · time ends/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Manage this quiz' })).toHaveAttribute(
      'href',
      '/admin/results/quizzes/6',
    )
    expect(screen.queryByRole('button', { name: /Add time|Let them start/ })).not.toBeInTheDocument()
  })

  it('says nothing about leaving a quiz when the API leaves it out', async () => {
    mockApi([VIEW], base)
    renderAt('/admin/results/learners/11')
    await screen.findByRole('heading', { name: 'Ann Ames' })
    expect(screen.queryByText(/leave the quiz|switched tab|another window/)).not.toBeInTheDocument()
  })

  it('puts the courses and modules in a side panel, lessons jumping to their activities', async () => {
    mockApi([VIEW], base)
    renderAt('/admin/results/learners/11')
    const panel = await screen.findByRole('navigation', { name: 'Courses for Ann Ames' })
    expect(within(panel).getByRole('link', { name: /CX Onboarding/ })).toHaveAttribute(
      'href',
      '/admin/results/learners/11?course=1',
    )
    const lessons = within(panel).getByRole('list', { name: 'Lessons in Pipelines' })
    expect(within(lessons).getByRole('link', { name: 'Pipelines' })).toHaveAttribute(
      'href',
      '#lesson-201',
    )
    // A lesson with nothing to show below is plain text, not a dead link.
    expect(within(lessons).queryByRole('link', { name: 'Wrap-up' })).toBeNull()
    expect(document.getElementById('lesson-201')).toHaveTextContent('Sources quiz')
  })

  it('shows the same score tables as My progress, with the mentor’s score, then the detail', async () => {
    mockApi([VIEW], base)
    renderAt('/admin/results/learners/11')
    const quizzes = await screen.findByRole('table', { name: 'Quizzes in CX Onboarding' })
    expect(within(quizzes).getByRole('link', { name: 'Sources quiz' })).toHaveAttribute(
      'href',
      '#activity-6',
    )
    const rated = screen.getByRole('table', { name: 'Mentor-rated work in CX Onboarding' })
    expect(within(rated).getByRole('columnheader', { name: 'Score' })).toBeInTheDocument()
    expect(rated).toHaveTextContent('4.25 / 5')
    expect(rated).toHaveTextContent('Clear and kind.')
    const heading = screen.getByRole('heading', { name: 'Activities, attempts and ratings' })
    expect(
      quizzes.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
  })

  it('shows how much of a video was watched, and why it deserves a look', async () => {
    const withVideo = structuredClone(DETAIL)
    withVideo.courses[0].activities.push({
      id: 7,
      title: 'Ingestion walkthrough',
      type: 'video',
      lesson: 'Pipelines',
      required: true,
      state: 'started',
      scored: false,
      best_score: null,
      attempts: [],
      max_attempts: 3,
      watch: {
        watched_fraction: 0.5,
        needs_review: true,
        reasons: ['Reported more watching than real time allows', 'Played in several tabs or devices at once'],
        fidelity: 'verified',
      },
    } as never)
    mockApi([VIEW], { 'GET /api/v1/admin/results/learners/11/': { body: withVideo } })
    renderAt('/admin/results/learners/11')
    const row = (await screen.findByText('Ingestion walkthrough')).closest('li') as HTMLElement
    expect(row).toHaveTextContent('Video')
    expect(row).toHaveTextContent('Watched 50%')
    expect(row).toHaveTextContent(
      'Worth a look: reported more watching than real time allows; played in several tabs or devices at once',
    )
    expect(within(row).queryByRole('button', { name: 'Reset attempts' })).not.toBeInTheDocument()
  })

  it('shows a Google Drive video as confirmed by the learner, with no percentage', async () => {
    const drive = structuredClone(DETAIL)
    drive.courses[0].activities.push({
      id: 7,
      title: 'Drive walkthrough',
      type: 'video',
      lesson: 'Pipelines',
      required: true,
      state: 'completed',
      scored: false,
      best_score: null,
      attempts: [],
      max_attempts: 3,
      watch: { watched_fraction: null, needs_review: false, reasons: [], fidelity: 'self_reported' },
    } as never)
    mockApi([VIEW], { 'GET /api/v1/admin/results/learners/11/': { body: drive } })
    renderAt('/admin/results/learners/11')
    const row = (await screen.findByText('Drive walkthrough')).closest('li') as HTMLElement
    expect(row).toHaveTextContent('Confirmed by the learner')
    expect(row).not.toHaveTextContent('%')
  })

  it('does not flag a clean video', async () => {
    const clean = structuredClone(DETAIL)
    clean.courses[0].activities.push({
      id: 7,
      title: 'Walkthrough',
      type: 'video',
      lesson: 'Pipelines',
      required: true,
      state: 'completed',
      scored: false,
      best_score: null,
      attempts: [],
      max_attempts: 3,
      watch: { watched_fraction: 1, needs_review: false, reasons: [], fidelity: 'verified' },
    } as never)
    mockApi([VIEW], { 'GET /api/v1/admin/results/learners/11/': { body: clean } })
    renderAt('/admin/results/learners/11')
    const row = (await screen.findByText('Walkthrough')).closest('li') as HTMLElement
    expect(row).toHaveTextContent('Watched 100%')
    expect(row).toHaveTextContent('Watched') // the status chip
    expect(row).not.toHaveTextContent('Worth a look')
  })

  it('does not offer a reset to someone who may only view', async () => {
    mockApi([VIEW], base)
    renderAt('/admin/results/learners/11')
    await screen.findByText('Best 50%')
    expect(screen.queryByRole('button', { name: 'Reset attempts' })).not.toBeInTheDocument()
  })

  it('asks first, then resets, then shows the fresh state', async () => {
    let reset = false
    const calls = mockApi([VIEW, MANAGE], {
      'GET /api/v1/admin/results/learners/11/': () => ({
        body: reset
          ? {
              ...DETAIL,
              courses: [
                {
                  ...DETAIL.courses[0],
                  activities: DETAIL.courses[0].activities.map((a) =>
                    a.scored ? { ...a, attempts: [], best_score: null, state: 'not_started' } : a,
                  ),
                },
              ],
            }
          : DETAIL,
      }),
      'DELETE /api/v1/admin/results/learners/11/activities/6/attempts/': () => {
        reset = true
        return { status: 204 }
      },
    })
    renderAt('/admin/results/learners/11')
    fireEvent.click(await screen.findByRole('button', { name: 'Reset attempts' }))

    const dialog = await screen.findByRole('alertdialog')
    expect(dialog).toHaveTextContent('Ann Ames’s 2 attempts at “Sources quiz”')
    expect(dialog).toHaveTextContent('recorded in the audit log')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Reset attempts' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
    await waitFor(() => expect(screen.queryByText('Best 50%')).not.toBeInTheDocument())
    expect(screen.queryByRole('button', { name: 'Reset attempts' })).not.toBeInTheDocument()
    expect(document.getElementById('activity-6')).toHaveTextContent('Not started')
  })

  it('cancelling leaves everything alone', async () => {
    const calls = mockApi([VIEW, MANAGE], base)
    renderAt('/admin/results/learners/11')
    fireEvent.click(await screen.findByRole('button', { name: 'Reset attempts' }))
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    expect(screen.getByText('Best 50%')).toBeInTheDocument()
  })

  it('shows the server’s reason when a reset is refused', async () => {
    mockApi([VIEW, MANAGE], {
      ...base,
      'DELETE /api/v1/admin/results/learners/11/activities/6/attempts/': {
        status: 403,
        body: { detail: 'You do not have permission to perform this action.' },
      },
    })
    renderAt('/admin/results/learners/11')
    fireEvent.click(await screen.findByRole('button', { name: 'Reset attempts' }))
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Reset attempts' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('You do not have permission')
  })

  it('handles an unknown learner', async () => {
    mockApi([VIEW], {})
    renderAt('/admin/results/learners/99')
    expect(await screen.findByText('Learner not found')).toBeInTheDocument()
  })

  it('says so when the learner is not on a course now', async () => {
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/11/': { body: { ...DETAIL, courses: [], enrolled: [] } },
    })
    renderAt('/admin/results/learners/11')
    expect(await screen.findByText('Ann Ames isn’t enrolled on a course right now.')).toBeInTheDocument()
  })

  it('folds work on an older version under Earlier versions, out of the current course', async () => {
    const older = { ...DETAIL.courses[0], version_id: 9, version: 0, title: 'CX Onboarding' }
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/11/': { body: { ...DETAIL, courses: [older, DETAIL.courses[0]] } },
    })
    renderAt('/admin/results/learners/11')
    const summary = await screen.findByText(/Earlier versions and past courses \(1\)/)
    const earlier = summary.closest('details')!
    expect(earlier).not.toHaveAttribute('open')
    expect(within(earlier).getByText('2 of 3 lessons completed')).toBeInTheDocument()
  })

  it('opens the course they came from, with the others in the side panel', async () => {
    const second = { ...ENROLLED, course_id: 2, version_id: 20, enrollment_id: 32, title: 'Escalations' }
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/11/': { body: { ...DETAIL, enrolled: [ENROLLED, second] } },
    })
    renderAt('/admin/results/learners/11?course=2')
    expect(await screen.findByRole('region', { name: 'Escalations' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'CX Onboarding' })).toBeNull()
    // The other course is one click away in the side panel.
    const panel = screen.getByRole('navigation', { name: 'Courses for Ann Ames' })
    fireEvent.click(within(panel).getByRole('link', { name: /CX Onboarding/ }))
    expect(await screen.findByRole('region', { name: 'CX Onboarding' })).toBeInTheDocument()
  })

  it('shows the course score breakdown and lets a manager revoke the certificate with a reason', async () => {
    const cert = {
      id: 9,
      code: 'ABCDEFGHJK',
      name: 'Ann Ames',
      employee_id: null,
      course_title: 'CX Onboarding',
      course_id: 1,
      issued_at: '2026-10-21T10:00:00Z',
      score: 0.9,
      threshold: 70,
      revoked: false,
      revoked_at: null,
      revoked_reason: '',
    }
    const withCert = {
      ...DETAIL,
      certificates: [cert],
      enrolled: [
        {
          ...ENROLLED,
          certification: {
            enabled: true,
            threshold: 70,
            score: 0.9,
            missing: [],
            eligible: true,
            parts: {
              quiz: { average: 0.9, scored: 2, items: 2, weight: 1 },
              practice: { average: null, scored: 0, items: 0, weight: 1 },
              rated: { average: 0.8, scored: 1, items: 1, weight: 0 },
            },
            certificate: { id: 9, code: 'ABCDEFGHJK', issued_at: cert.issued_at, score: 0.9 },
          },
        },
      ],
    }
    const calls = mockApi([VIEW, 'enrollment.manage_enrollments'], {
      'GET /api/v1/admin/results/learners/11/': { body: withCert },
      'POST /api/v1/admin/certificates/9/revoke/': { body: { ...cert, revoked: true } },
    })
    renderAt('/admin/results/learners/11')
    const panel = await screen.findByLabelText('Certificate')
    expect(panel).toHaveTextContent('Earned')
    expect(within(panel).getByRole('link', { name: 'ABCDEFGHJK' })).toHaveAttribute(
      'href',
      '/certificates/ABCDEFGHJK',
    )
    const parts = within(panel).getByRole('list', { name: 'How the course score is made up' })
    expect(parts).toHaveTextContent('Quizzes90%')
    expect(parts).toHaveTextContent('not counted')
    expect(parts).not.toHaveTextContent('Practice tickets')

    fireEvent.click(within(panel).getByRole('button', { name: 'Revoke' }))
    const dialog = await screen.findByRole('alertdialog')
    const confirm = within(dialog).getByRole('button', { name: 'Revoke' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(dialog).getByLabelText('Reason'), { target: { value: 'Copied' } })
    fireEvent.click(confirm)
    await waitFor(() =>
      expect(calls.find((c) => c.path.endsWith('/revoke/'))?.body).toEqual({ reason: 'Copied' }),
    )
  })

  it('offers no revoke to someone who may only view results', async () => {
    const cert = {
      id: 9, code: 'ABCDEFGHJK', name: 'Ann Ames', employee_id: null, course_title: 'CX Onboarding',
      course_id: 1, issued_at: '2026-10-21T10:00:00Z', score: 0.9, threshold: 70, revoked: false,
    }
    mockApi([VIEW], {
      'GET /api/v1/admin/results/learners/11/': { body: { ...DETAIL, certificates: [cert] } },
    })
    renderAt('/admin/results/learners/11')
    await screen.findByLabelText('Certificate')
    expect(screen.queryByRole('button', { name: 'Revoke' })).not.toBeInTheDocument()
  })
})

describe('Quizzes', () => {
  const QUIZ = {
    id: 6,
    title: 'Sources quiz',
    course: 'CX Onboarding',
    course_id: 1,
    version: 1,
    lesson: 'Pipelines',
    required: true,
    learners: 4,
    passed: 2,
    not_passed: 1,
    in_progress: 1,
    average_best_score: 0.625,
  }

  it('summarises each quiz and links to its learners', async () => {
    mockApi([VIEW], {
      'GET /api/v1/admin/results/courses/': COURSES,
      'GET /api/v1/admin/results/quizzes/': { body: page([QUIZ]) },
    })
    renderAt('/admin/results/quizzes')
    const link = await screen.findByRole('link', { name: /Sources quiz/ })
    expect(link).toHaveAttribute('href', '/admin/results/quizzes/6')
    const row = link.closest('tr')!
    expect(row).toHaveTextContent('CX Onboarding · Pipelines')
    expect(row).toHaveTextContent('63%')
  })

  it('lists who tried a quiz, with their state and best score', async () => {
    mockApi([VIEW], {
      'GET /api/v1/admin/results/quizzes/6/': {
        body: {
          id: 6,
          title: 'Sources quiz',
          course: 'CX Onboarding',
          version: 1,
          lesson: 'Pipelines',
          max_attempts: 2,
          learners: [
            { user_id: 11, name: 'Ann Ames', email: 'ann@example.com', state: 'completed', attempts: 2, best_score: 1, last_score: 1, last_attempt_at: '2026-10-21T10:00:00Z' },
            { user_id: 12, name: 'bob@example.com', email: 'bob@example.com', state: 'exhausted', attempts: 2, best_score: 0.5, last_score: 0.5, last_attempt_at: '2026-10-21T10:00:00Z' },
          ],
        },
      },
    })
    renderAt('/admin/results/quizzes/6')
    expect(await screen.findByRole('heading', { name: 'Sources quiz' })).toBeInTheDocument()
    const ann = screen.getByRole('link', { name: /Ann Ames/ }).closest('tr')!
    expect(ann).toHaveTextContent('Passed')
    expect(ann).toHaveTextContent('100%')
    expect(screen.getByRole('link', { name: /Ann Ames/ })).toHaveAttribute('href', '/admin/results/learners/11')
    expect(screen.getByRole('columnheader', { name: 'Attempts (of 2)' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /bob@example.com/ }).closest('tr')).toHaveTextContent('Not passed')
    // No marked written attempts: no Marks column.
    expect(screen.queryByRole('columnheader', { name: 'Marks' })).not.toBeInTheDocument()
  })

  it('links each marked attempt to its per-question marks', async () => {
    const row = { email: 'x@example.com', state: 'completed', best_score: 1, last_score: 1, last_attempt_at: '2026-10-21T10:00:00Z' }
    mockApi([VIEW], {
      'GET /api/v1/admin/results/quizzes/6/': {
        body: {
          id: 6,
          title: 'Mixed quiz',
          course: 'CX Onboarding',
          version: 1,
          lesson: 'Pipelines',
          max_attempts: 2,
          learners: [
            { ...row, user_id: 11, name: 'Ann Ames', attempts: 1, marked: [{ number: 1, review_id: 40 }] },
            { ...row, user_id: 12, name: 'Bob B', attempts: 2, marked: [{ number: 1, review_id: 41 }, { number: 2, review_id: 42 }] },
            { ...row, user_id: 13, name: 'Cy C', attempts: 1, marked: [] },
          ],
        },
      },
    })
    renderAt('/admin/results/quizzes/6')
    expect(await screen.findByRole('columnheader', { name: 'Marks' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View breakdown of Ann Ames’s attempt 1' })).toHaveAttribute('href', '/admin/ratings/quiz/40')
    const bob = screen.getByRole('link', { name: /^Bob B/ }).closest('tr')!
    expect(within(bob).getByRole('link', { name: 'View breakdown of Bob B’s attempt 2' })).toHaveTextContent('Attempt 2')
    const cy = screen.getByRole('link', { name: /^Cy C/ }).closest('tr')!
    expect(within(cy).queryByRole('link', { name: /View breakdown/ })).not.toBeInTheDocument()
  })

  function heldQuiz(release: Record<string, unknown>) {
    return {
      id: 6,
      title: 'DBMS Set A',
      course: 'Intern Training',
      version: 1,
      lesson: 'Assessment',
      max_attempts: 1,
      learners: [
        { user_id: 11, name: 'Ann Ames', email: 'ann@example.com', state: 'completed', attempts: 1, best_score: 0.8, last_score: 0.8, last_attempt_at: '2026-12-12T05:00:00Z', release_status: 'ready', run: null },
        { user_id: 12, name: 'Bob B', email: 'bob@example.com', state: 'started', attempts: 0, best_score: null, last_score: null, last_attempt_at: null, release_status: 'in_progress', run: { in_progress: true, started_at: '2026-12-12T04:35:00Z', deadline: '2026-12-12T05:35:00Z', saved_at: null, unlocked_until: null } },
        { user_id: 13, name: 'Cy C', email: 'cy@example.com', state: 'not_started', attempts: 0, best_score: null, last_score: null, last_attempt_at: null, release_status: 'not_started', run: null },
      ],
      release: {
        held: true,
        ready: 1,
        published: 0,
        awaiting_marks: 0,
        in_progress: [],
        closes_at: '2026-12-12T06:00:00Z',
        review_open: true,
        can_publish: true,
        blocking: null,
        ...release,
      },
    }
  }

  it('runs a scheduled quiz from one page: plain status for everyone who can take it', async () => {
    mockApi([VIEW, 'progress.manage_exams', 'manual_sim.rate_submissions'], {
      'GET /api/v1/admin/results/quizzes/6/': {
        body: heldQuiz({
          in_progress: [{ learner_id: 12, learner: 'Bob B', deadline: '2026-12-12T05:35:00Z' }],
          review_open: false,
          can_publish: false,
          blocking: 'x',
        }),
      },
    })
    renderAt('/admin/results/quizzes/6')
    const row = (name: string) => screen.getByRole('link', { name: new RegExp(name) }).closest('tr')!
    await screen.findByRole('region', { name: 'Results' })
    expect(row('Ann Ames')).toHaveTextContent('Marked · results not published yet')
    expect(row('Bob B')).toHaveTextContent(/Taking it now · time ends/)
    expect(row('Cy C')).toHaveTextContent('Not started')
    expect(within(row('Bob B')).getByRole('button', { name: 'Add time' })).toBeInTheDocument()
    expect(within(row('Cy C')).getByRole('button', { name: 'Let them start' })).toBeInTheDocument()
    expect(within(row('Ann Ames')).queryByRole('button')).not.toBeInTheDocument()
    const panel = screen.getByRole('region', { name: 'Results' })
    expect(panel).toHaveTextContent(/Waiting for Bob B to finish \(their time ends/)
    expect(within(panel).getByRole('button', { name: 'Publish 1 result' })).toBeDisabled()
    // No backend words anywhere on the page.
    expect(document.body.textContent).not.toMatch(/run_deadline|unlocked_until|release_stage|in_progress/)
  })

  it('gives a learner more time from their row', async () => {
    const calls = mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/quizzes/6/': { body: heldQuiz({}) },
      'POST /api/v1/admin/results/learners/12/activities/6/extend/': {
        body: { deadline: ['a', 'b'], minutes: 15 },
      },
    })
    renderAt('/admin/results/quizzes/6')
    fireEvent.click(await screen.findByRole('button', { name: 'Add time' }))
    const dialog = screen.getByRole('dialog', { name: 'Give Bob B more time' })
    fireEvent.change(within(dialog).getByLabelText('Extra minutes'), { target: { value: '15' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add time' }))
    expect(await screen.findByText('Gave Bob B 15 more minutes.')).toBeInTheDocument()
    expect(calls).toContainEqual(
      expect.objectContaining({
        method: 'POST',
        path: '/api/v1/admin/results/learners/12/activities/6/extend/',
        body: { minutes: 15 },
      }),
    )
  })

  it('lets one learner start until a chosen time', async () => {
    const calls = mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/quizzes/6/': { body: heldQuiz({}) },
      'POST /api/v1/admin/results/learners/13/activities/6/unlock/': {
        body: { unlocked_until: [null, 'x'], attempt_ends_at_unlock: false },
      },
    })
    renderAt('/admin/results/quizzes/6')
    fireEvent.click(await screen.findByRole('button', { name: 'Let them start' }))
    const dialog = screen.getByRole('dialog', { name: 'Let Cy C start the quiz' })
    fireEvent.change(within(dialog).getByLabelText('They can start until'), {
      target: { value: '2026-12-13T10:00' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Allow' }))
    expect(await screen.findByText('Cy C can start until then.')).toBeInTheDocument()
    expect(calls).toContainEqual(
      expect.objectContaining({
        method: 'POST',
        path: '/api/v1/admin/results/learners/13/activities/6/unlock/',
        body: { until: new Date('2026-12-13T10:00').toISOString() },
      }),
    )
  })

  it('offers a retake to someone marked and not passed, and says it is one more attempt', async () => {
    const base = heldQuiz({})
    const quiz = {
      ...base,
      learners: [{ ...base.learners[0], state: 'exhausted', best_score: 0.3, last_score: 0.3 }],
    }
    const calls = mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/quizzes/6/': { body: quiz },
      'POST /api/v1/admin/results/learners/11/activities/6/unlock/': {
        body: { unlocked_until: [null, 'x'], attempt_ends_at_unlock: false },
      },
    })
    renderAt('/admin/results/quizzes/6')
    fireEvent.click(await screen.findByRole('button', { name: 'Allow a retake' }))
    const dialog = screen.getByRole('dialog', { name: 'Let Ann Ames retake the quiz' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Allow' }))
    expect(
      await screen.findByText('Ann Ames can start one more attempt until then.'),
    ).toBeInTheDocument()
    expect(calls).toContainEqual(
      expect.objectContaining({
        method: 'POST',
        path: '/api/v1/admin/results/learners/11/activities/6/unlock/',
      }),
    )
  })

  it('confirms publishing with the number of results', async () => {
    const calls = mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/quizzes/6/': { body: heldQuiz({}) },
      'POST /api/v1/admin/results/quizzes/6/publish/': {
        body: { published: 1, learners: 1, release: heldQuiz({}).release },
      },
    })
    renderAt('/admin/results/quizzes/6')
    fireEvent.click(await screen.findByRole('button', { name: 'Publish 1 result' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Publish 1 result?' })
    expect(dialog).toHaveTextContent('1 learner will see their final score')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Publish' }))
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({ method: 'POST', path: '/api/v1/admin/results/quizzes/6/publish/' }),
      ),
    )
  })

  it('lets marked results be published while others still wait for marks', async () => {
    mockApi([VIEW, 'progress.manage_exams'], {
      'GET /api/v1/admin/results/quizzes/6/': { body: heldQuiz({ awaiting_marks: 2 }) },
    })
    renderAt('/admin/results/quizzes/6')
    const panel = await screen.findByRole('region', { name: 'Results' })
    expect(panel).toHaveTextContent(
      '2 attempts are still waiting for marks. You can publish the marked ones now',
    )
    fireEvent.click(within(panel).getByRole('button', { name: 'Publish 1 result' }))
    expect(screen.getByRole('alertdialog', { name: 'Publish 1 result?' })).toHaveTextContent(
      '2 attempts still waiting for marks stay hidden until you publish again.',
    )
  })

  it('hides what an admin can’t do: no actions, no Publish, no marking link', async () => {
    mockApi([VIEW], {
      'GET /api/v1/admin/results/quizzes/6/': { body: heldQuiz({ awaiting_marks: 1 }) },
    })
    renderAt('/admin/results/quizzes/6')
    await screen.findByRole('region', { name: 'Results' })
    expect(screen.queryByRole('columnheader', { name: 'Actions' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Publish|Add time|Let them start/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open the marking queue' })).not.toBeInTheDocument()
  })
})

describe('Audit log', () => {
  const ENTRY = {
    id: 1,
    created_at: '2026-10-21T10:00:00Z',
    actor: 'adm@example.com',
    action: 'results.reset_attempts',
    target_type: 'activity',
    target_id: '6',
    target: 'bob@example.com · Sources quiz',
    changes: { attempts_deleted: 2, previous_state: 'exhausted' },
    ip_address: '10.0.0.1',
  }

  it('shows who did what, to what, with the details', async () => {
    mockApi([AUDIT], {
      'GET /api/v1/admin/audit/': { body: page([ENTRY]) },
      'GET /api/v1/admin/audit/actions/': { body: { results: ['results.export', 'results.reset_attempts'] } },
    })
    renderAt('/admin/audit')
    const row = (await screen.findByText('adm@example.com')).closest('tr')!
    expect(row).toHaveTextContent('Reset attempts')
    expect(row).toHaveTextContent('bob@example.com · Sources quiz')
    expect(row).toHaveTextContent('attempts deleted: 2')
    expect(row).toHaveTextContent('previous state: exhausted')
  })

  it('filters by action and by search', async () => {
    const calls = mockApi([AUDIT], {
      'GET /api/v1/admin/audit/': { body: page([ENTRY]) },
      'GET /api/v1/admin/audit/actions/': { body: { results: ['results.export', 'results.reset_attempts'] } },
    })
    renderAt('/admin/audit')
    await screen.findByText('adm@example.com')
    await screen.findByRole('option', { name: 'Export' })
    fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'results.export' } })
    await waitFor(() => expect(calls.some((c) => c.query.get('action') === 'results.export')).toBe(true))
    fireEvent.change(screen.getByLabelText('Search the audit log'), { target: { value: 'bob' } })
    await waitFor(() => expect(calls.some((c) => c.query.get('search') === 'bob')).toBe(true))
  })

  it('is honest when nothing has been logged', async () => {
    mockApi([AUDIT], {
      'GET /api/v1/admin/audit/': { body: page([]) },
      'GET /api/v1/admin/audit/actions/': { body: { results: [] } },
    })
    renderAt('/admin/audit')
    expect(await screen.findByText('Nothing has been logged yet.')).toBeInTheDocument()
  })
})
