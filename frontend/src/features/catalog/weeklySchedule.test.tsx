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

  it('shows the day a waiting lesson opens', async () => {
    mockLearnerApi({ progressExtra: waiting })
    renderAt('/courses/1/lessons/7')
    expect(await screen.findByText('This lesson isn’t open yet')).toBeInTheDocument()
    expect(screen.getByText('Mon 14 Dec')).toBeInTheDocument()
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
