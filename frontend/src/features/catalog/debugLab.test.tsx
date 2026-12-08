import { act, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActivitySummary, DebugLabItem, ProgressDebugLab } from '../../lib/api'
import { DebugLabActivity } from './activities/DebugLabActivity'
import type { CourseContext } from './courseContext'
import { ProgressScores } from './ProgressScores'
import { INERT_PROGRESS, type Progress } from './useProgress'

const auth = vi.hoisted(() => ({ user: { debug_lab_url: '/api/v1/debug-lab/launch/' } as object }))
vi.mock('../../lib/auth', () => ({ useAuth: () => ({ user: auth.user }) }))

beforeEach(() => {
  auth.user = { debug_lab_url: '/api/v1/debug-lab/launch/' }
})

const LAB: ActivitySummary = {
  id: 7,
  activity_type: 'debug_lab',
  title: 'MySQL incidents',
  is_required: true,
  points: 0,
  order: 0,
  max_attempts: 0,
  completable: true,
  config: { source: 'mysql', part: 'A' },
}

function report(over: Partial<DebugLabItem> = {}): DebugLabItem {
  return {
    source: 'mysql',
    part: 'A',
    source_label: 'MySQL',
    part_label: 'Docs & logs',
    status: 'in_progress',
    done: 3,
    total: 5,
    graded: 0,
    score: null,
    scores_visible: false,
    incidents: [],
    updated_at: '2026-12-07T10:00:00Z',
    ...over,
  }
}

function setup(options: { item?: DebugLabItem; state?: 'completed'; preview?: boolean } = {}) {
  const progress: Progress = {
    ...INERT_PROGRESS,
    available: true,
    activities: options.state ? { 7: options.state } : {},
    debugLab: options.item ? { 7: options.item } : {},
    refresh: vi.fn(async () => {}),
  }
  const context = { preview: options.preview ?? false, progress } as unknown as CourseContext
  render(
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={context} />}>
          <Route index element={<DebugLabActivity activity={LAB} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
  return progress
}

describe('Debug Lab activity', () => {
  it('opens Debug Lab at this lab, signed in, in a new tab', () => {
    setup()
    expect(screen.getByText(/Debug Lab · MySQL, Part A: Docs & logs · Not started · Required/))
    const link = screen.getByRole('link', { name: 'Open Debug Lab (opens in a new tab)' })
    expect(link).toHaveAttribute('href', '/api/v1/debug-lab/launch/?activity=7')
    expect(link).toHaveAttribute('target', '_blank')
    expect(screen.queryByRole('button', { name: /complete|done/i })).toBeNull()
  })

  it('says how many incidents are submitted, and nothing about a score it may not show', () => {
    setup({ item: report({ graded: 2, score: null }) })
    expect(screen.getByText(/3 of 5 incidents submitted/)).toBeInTheDocument()
    expect(screen.queryByText(/Score/)).toBeNull()
  })

  it('shows the trainer’s score when Debug Lab lets interns see it', () => {
    setup({ item: report({ graded: 2, score: 0.75, scores_visible: true }) })
    expect(screen.getByText(/Score 75% · 2 graded/)).toBeInTheDocument()
  })

  it('is complete once Debug Lab says so', () => {
    setup({ state: 'completed', item: report({ status: 'complete', done: 5 }) })
    expect(screen.getByText(/· Complete ·/)).toBeInTheDocument()
  })

  it('says plainly when nothing is switched on for it in Debug Lab yet', () => {
    setup({ item: report({ status: 'not_open', done: 0, total: 0 }) })
    expect(screen.getByText(/Not open in Debug Lab yet/)).toBeInTheDocument()
  })

  it('looks again for results on coming back from Debug Lab', async () => {
    const progress = setup()
    act(() => screen.getByRole('link', { name: /Open Debug Lab/ }).click())
    await act(async () => document.dispatchEvent(new Event('visibilitychange')))
    expect(progress.refresh).toHaveBeenCalled()
  })

  it('is inert in an author’s preview', () => {
    setup({ preview: true })
    expect(screen.getByRole('button', { name: /Open Debug Lab/ })).toBeDisabled()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText(/Preview — nothing is recorded/)).toBeInTheDocument()
  })

  it('says so when Debug Lab isn’t set up here', () => {
    auth.user = { debug_lab_url: '' }
    setup()
    expect(screen.getByText('Debug Lab isn’t set up here')).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })
})

describe('Debug Lab in the scores tables', () => {
  const lab = (over: Partial<ProgressDebugLab> = {}): ProgressDebugLab => ({
    ...report({ status: 'complete', done: 5, graded: 2, score: 0.5 }),
    activity_id: 7,
    lesson_id: 3,
    lesson_title: 'MySQL',
    title: 'MySQL incidents',
    required: true,
    ...over,
  })
  const show = (labs: ProgressDebugLab[], staff = false) =>
    render(
      <MemoryRouter>
        <ProgressScores
          course={{ title: 'Onboarding', quizzes: [], practice: [], rated: [], debug_lab: labs }}
          hrefOf={() => '/x'}
          staff={staff}
        />
      </MemoryRouter>,
    )

  it('staff always see the score', () => {
    show([lab()], true)
    const table = screen.getByRole('table', { name: 'Debug Lab work in Onboarding' })
    expect(within(table).getByRole('columnheader', { name: 'Score' })).toBeInTheDocument()
    expect(within(table).getByText('50%')).toBeInTheDocument()
    expect(within(table).getByText(/MySQL, Part A: Docs & logs · MySQL/)).toBeInTheDocument()
  })

  it('a learner sees no score column unless Debug Lab shows scores', () => {
    show([lab({ score: null })])
    const table = screen.getByRole('table', { name: 'Debug Lab work in Onboarding' })
    expect(within(table).queryByRole('columnheader', { name: 'Score' })).toBeNull()
    expect(within(table).getByText('Complete')).toBeInTheDocument()
  })
})
