import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { LearnerLiveSession, LiveMaterial } from '../../lib/api'
import { LiveSessionCard } from '../catalog/LiveSessionCard'
import { LinkActivityDialog } from './LinkActivityDialog'
import { liveApi, type LinkableActivity, type LiveSessionRow } from './liveApi'

afterEach(() => vi.unstubAllGlobals())

function session(after: LiveMaterial[], before: LiveMaterial[] = []): LearnerLiveSession {
  return {
    id: 1,
    title: 'Kick-off',
    starts_at: '2026-12-14T10:30:00Z',
    ends_at: '2026-12-14T11:30:00Z',
    status: 'ended',
    trainer: null,
    join_url: null,
    before,
    after,
    module_id: null,
    week: null,
  } as LearnerLiveSession
}

const quiz = (extra: Partial<LiveMaterial>): LiveMaterial => ({
  id: 7,
  kind: 'activity',
  when: 'after',
  title: 'Quiz B',
  activity_id: 70,
  activity_type: 'mcq',
  lesson_id: 12,
  state: 'open',
  ...extra,
})

function card(s: LearnerLiveSession) {
  return render(
    <MemoryRouter>
      <LiveSessionCard session={s} />
    </MemoryRouter>,
  )
}

describe('the learner card: links to the course’s own quiz or activity', () => {
  it('an open quiz is a plain link to its lesson', () => {
    card(session([quiz({})]))
    const link = screen.getByRole('link', { name: 'Quiz B' })
    expect(link).toHaveAttribute('href', '/lessons/12')
    expect(link).not.toHaveAttribute('target')
    expect(screen.getByText('Quiz')).toBeInTheDocument()
  })

  it.each([
    [
      'locked',
      { lock: { blocked_by: 5, blocked_by_title: 'Lesson A', opens_on: null } },
      'Unlocks when you complete “Lesson A”',
    ],
    ['read_only', {}, 'Read only for now'],
    ['results_only', {}, 'Results only'],
    ['closed', {}, 'Closed'],
  ] as const)('%s says so in the course page’s words', (state, extra, text) => {
    card(session([quiz({ state, ...extra })]))
    expect(screen.getByText(text)).toBeInTheDocument()
    // Still a link to the lesson, which explains (and decides) the rest.
    expect(screen.getByRole('link', { name: 'Quiz B' })).toHaveAttribute('href', '/lessons/12')
  })

  it('a scheduled quiz not open yet says when it opens', () => {
    card(session([quiz({ state: 'not_open', opens_at: '2026-12-20T04:30:00Z' })]))
    expect(screen.getByText(/^Opens /)).toBeInTheDocument()
  })

  it('a mentor-rated activity is labelled as such', () => {
    card(session([quiz({ title: 'Ticket review', activity_type: 'manual_sim' })]))
    expect(screen.getByText('Mentor-rated')).toBeInTheDocument()
  })

  it('an external link opens in a new tab, safely, and says it leaves the site', () => {
    card(
      session([
        {
          id: 9,
          kind: 'link',
          when: 'after',
          title: 'Feedback form',
          url: 'https://docs.google.com/forms/d/x',
          description: 'Two minutes',
        },
      ]),
    )
    const link = screen.getByRole('link', { name: 'Feedback form' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(link.getAttribute('rel')?.split(' ')).toEqual(
      expect.arrayContaining(['noopener', 'noreferrer']),
    )
    expect(screen.getByText('Two minutes')).toBeInTheDocument()
    expect(
      screen.getByText('docs.google.com · Opens outside the training site'),
    ).toBeInTheDocument()
    // Nothing claims to know whether they filled it in.
    expect(document.body.textContent).not.toMatch(/done|submitted|complete/i)
  })
})

const ROW = { id: 3, course: { id: 1, title: 'C' } } as unknown as LiveSessionRow

function linkable(activities: LinkableActivity[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => ({
      ok: true,
      status: 200,
      statusText: 'OK',
      json: async () =>
        url.endsWith('/sessions/3/linkable/') ? { version: 2, activities } : { detail: 'x' },
    })),
  )
}

const QUIZ: LinkableActivity = {
  id: 70,
  title: 'Quiz B',
  type: 'mcq',
  module: 'Module B',
  lesson: 'Lesson B',
  timing: null,
  hidden: null,
  linked: false,
}

describe('the admin dialog for adding one under After', () => {
  it('warns that adding a quiz does not schedule it, and shows what does', async () => {
    linkable([QUIZ, { ...QUIZ, id: 71, title: 'Exam', hidden: 'manual' }])
    const onAdd = vi.fn()
    render(<LinkActivityDialog session={ROW} onClose={() => {}} onAdd={onAdd} />)
    const select = await screen.findByRole('combobox', { name: 'Quiz or activity' })
    fireEvent.change(select, { target: { value: '70' } })
    const note = screen.getByRole('note')
    expect(note).toHaveTextContent(
      'Adding this quiz to After does not schedule it. Learners may be able to take it before the session if its lesson and quiz settings allow.',
    )
    expect(note).toHaveTextContent('no times or hide set')
    fireEvent.change(select, { target: { value: '71' } })
    expect(screen.getByRole('note')).toHaveTextContent('Hidden until you show it')
    fireEvent.click(screen.getByRole('button', { name: 'Add under After' }))
    expect(onAdd).toHaveBeenCalledWith({ title: 'Exam', activity: 71 })
  })

  it('a mentor-rated activity says the hand-in still happens there', async () => {
    linkable([{ ...QUIZ, id: 80, title: 'Review', type: 'manual_sim' }])
    render(<LinkActivityDialog session={ROW} onClose={() => {}} onAdd={() => {}} />)
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: '80' } })
    expect(screen.getByRole('note')).toHaveTextContent('hand in their work')
  })

  it('one already added can’t be picked again', async () => {
    linkable([{ ...QUIZ, linked: true }])
    render(<LinkActivityDialog session={ROW} onClose={() => {}} onAdd={() => {}} />)
    const select = await screen.findByRole('combobox')
    const option = within(select).getByRole('option', { name: /Quiz B/ })
    expect(option).toBeDisabled()
    expect(option).toHaveTextContent('already added')
  })

  it('sends the link as an After activity', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 201,
      statusText: 'x',
      json: async () => ({}),
    }))
    vi.stubGlobal('fetch', fetchMock)
    await liveApi.addActivity(3, { title: 'Quiz B', activity: 70 })
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/sessions\/3\/materials\/$/)
    expect(JSON.parse(init.body as string)).toEqual({
      title: 'Quiz B',
      activity: 70,
      when: 'after',
      kind: 'activity',
    })
  })
})
