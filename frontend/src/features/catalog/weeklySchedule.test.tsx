import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { mockLearnerApi } from './testApi'
import { weekHeading } from './weekText'

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

afterEach(() => vi.unstubAllGlobals())

// The sample course: module 2 (lesson 3) in week 1, module 6 (lesson 7) in week 2.
const schedule = {
  starts_on: '2026-12-07',
  current: 1,
  weeks: [
    { number: 1, opens_on: '2026-12-07', ends_on: '2026-12-11', open: true, modules: [2] },
    { number: 2, opens_on: '2026-12-14', ends_on: '2026-12-18', open: false, modules: [6] },
  ],
}
const waiting = {
  schedule,
  locked: { 7: { blocked_by: null, blocked_by_title: null, opens_on: '2026-12-14' } },
}

describe('A course that opens week by week', () => {
  it('groups modules by week and says when a later week opens', async () => {
    mockLearnerApi({ progressExtra: waiting })
    renderAt('/courses/1')
    expect(await screen.findByText('Week 1 · 7–11 Dec · This week')).toBeInTheDocument()
    expect(screen.getByText('Week 2 · Opens Mon 14 Dec')).toBeInTheDocument()
  })

  it('tells someone who has finished this week when the next opens', async () => {
    mockLearnerApi({
      completedLessons: [3],
      progressExtra: { ...waiting, caught_up: true, next_lesson_id: null },
    })
    renderAt('/courses/1')
    expect(await screen.findByText('You’re all caught up for this week.')).toBeInTheDocument()
    expect(screen.getByText(/Week 2 opens Mon 14 Dec/)).toBeInTheDocument()
    const glance = screen.getByRole('region', { name: 'At a glance' })
    expect(glance).toHaveTextContent('All caught up for this week')
  })

  it('counts lessons open so far', async () => {
    mockLearnerApi({ completedLessons: [3], progressExtra: waiting })
    renderAt('/courses/1')
    const glance = await screen.findByRole('region', { name: 'At a glance' })
    expect(await within(glance).findByText('1 of 1 lesson open so far')).toBeInTheDocument()
  })

  it('shows the day a waiting lesson opens and offers this week’s next lesson', async () => {
    mockLearnerApi({ progressExtra: waiting })
    renderAt('/courses/1/lessons/7')
    expect(await screen.findByText('This lesson isn’t open yet')).toBeInTheDocument()
    expect(screen.getByText('Mon 14 Dec')).toBeInTheDocument()
    expect(screen.getByText(/Carry on with this week’s lessons/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Go to/ })).toHaveAttribute(
      'href',
      '/courses/1/lessons/3',
    )
  })

  it('tells someone caught up on a waiting lesson when more opens', async () => {
    mockLearnerApi({
      completedLessons: [3],
      progressExtra: { ...waiting, caught_up: true, next_lesson_id: null },
    })
    renderAt('/courses/1/lessons/7')
    expect(await screen.findByText('You’re all caught up for this week')).toBeInTheDocument()
    expect(screen.getByText(/More lessons open on/)).toHaveTextContent('Mon 14 Dec')
    expect(screen.queryByRole('link', { name: /Go to/ })).toBeNull()
    expect(screen.getByRole('link', { name: 'Back to the course' })).toBeInTheDocument()
  })

  it('without a lesson to offer, only says when it opens', async () => {
    mockLearnerApi({ progressExtra: { ...waiting, next_lesson_id: null } })
    renderAt('/courses/1/lessons/7')
    expect(await screen.findByText('This lesson isn’t open yet')).toBeInTheDocument()
    expect(screen.getByText(/counted from the day you started/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Go to/ })).toBeNull()
  })
})

describe('weekHeading', () => {
  const week = {
    number: 2,
    opens_on: '2026-12-14',
    ends_on: '2026-12-18',
    open: true,
    modules: [6],
  }
  const plan = { ...schedule, current: 2, weeks: [schedule.weeks[0], week] }

  it('calls the latest open week "this week" once its dates have started', () => {
    expect(weekHeading(week, plan, '2026-12-15')).toBe('Week 2 · 14–18 Dec · This week')
  })

  it('does not, for a week kept open before its dates', () => {
    expect(weekHeading(week, plan, '2026-12-11')).toBe('Week 2 · 14–18 Dec')
  })
})

describe('Live sessions on the course page', () => {
  const live = (over: object) => ({
    id: 1,
    title: 'Kick-off call',
    starts_at: '2026-12-08T04:30:00Z',
    ends_at: '2026-12-08T05:30:00Z',
    status: 'upcoming',
    trainer: { id: 3, name: 'Tara Trainer' },
    join_url: 'https://meet.example/x',
    before: [{ id: 5, kind: 'link', title: 'Pre-read', when: 'before', url: 'https://a.example' }],
    after: [],
    module_id: null,
    week: null,
    ...over,
  })
  // An L1-only workshop keeps the empty course week 2 for this learner (their week 2).
  const withGap = {
    starts_on: '2026-12-07',
    current: 1,
    weeks: [
      { number: 1, opens_on: '2026-12-07', ends_on: '2026-12-11', open: true, modules: [2] },
      {
        number: 2,
        opens_on: '2026-12-14',
        ends_on: '2026-12-18',
        open: false,
        modules: [],
        sessions_only: true,
        sessions: [2],
      },
      { number: 3, opens_on: '2026-12-21', ends_on: '2026-12-25', open: false, modules: [6] },
    ],
  }

  it('puts a session after its module, a session-only week in order, and the rest apart', async () => {
    mockLearnerApi({
      progressExtra: {
        schedule: withGap,
        live_sessions: [
          live({ id: 1, module_id: 2, week: 1 }),
          live({ id: 2, title: 'L1 workshop', week: 2, join_url: null }),
          live({ id: 3, title: 'Guest talk', starts_at: '2027-03-01T04:30:00Z' }),
        ],
      },
    })
    renderAt('/courses/1')
    const kickoff = await screen.findByRole('article', { name: 'Live session: Kick-off call' })
    expect(within(kickoff).getByRole('link', { name: 'Join' })).toHaveAttribute(
      'href',
      'https://meet.example/x',
    )
    expect(kickoff).toHaveTextContent('Tara Trainer')
    expect(within(kickoff).getByRole('link', { name: 'Pre-read' })).toBeInTheDocument()

    const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    const two = headings.indexOf('Week 2 · Live sessions · Opens Mon 14 Dec')
    const three = headings.indexOf('Week 3 · Opens Mon 21 Dec')
    expect(two).toBeGreaterThan(-1)
    expect(three).toBeGreaterThan(two)
    const workshop = screen.getByRole('article', { name: 'Live session: L1 workshop' })
    expect(within(workshop).queryByRole('link', { name: 'Join' })).toBeNull()
    // Laid out between the week 2 heading and the week 3 heading.
    const weekTwo = screen.getByText('Week 2 · Live sessions · Opens Mon 14 Dec')
    const weekThree = screen.getByText('Week 3 · Opens Mon 21 Dec')
    expect(weekTwo.compareDocumentPosition(workshop) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(workshop.compareDocumentPosition(weekThree) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    expect(screen.getByRole('heading', { name: 'Live sessions' })).toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Live session: Guest talk' })).toBeInTheDocument()
  })

  it('plays a ready recording after the session', async () => {
    mockLearnerApi({
      progressExtra: {
        live_sessions: [
          live({
            status: 'ended',
            join_url: null,
            after: [
              {
                id: 9,
                kind: 'video',
                title: 'Recording',
                when: 'after',
                media_asset: 4,
                video_url: '/api/v1/media/4/video/',
                poster_url: null,
              },
            ],
          }),
        ],
      },
    })
    renderAt('/courses/1')
    const card = await screen.findByRole('article', { name: 'Live session: Kick-off call' })
    expect(card).toHaveTextContent('Ended')
    expect(card.querySelector('video')).toHaveAttribute('src', '/api/v1/media/4/video/')
  })
})
