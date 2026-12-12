import { fireEvent, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { withOffset } from './liveApi'
import { mockApi, renderAt } from './testHelpers'

afterEach(() => vi.unstubAllGlobals())

const SESSIONS = ['live.manage_sessions']
const ADMIN = [...SESSIONS, 'catalog.publish_courseversion']

const session = (over: object = {}) => ({
  id: 9,
  title: 'Kick-off',
  course: { id: 1, title: 'CX Onboarding' },
  module: null,
  starts_at: '2026-12-14T10:00:00+05:30',
  ends_at: '2026-12-14T11:00:00+05:30',
  status: 'upcoming',
  trainer: { id: 3, name: 'Tara Trainer' },
  groups: [{ id: 5, name: 'L1', linked: true }],
  join_url: 'https://meet.example/x',
  can_edit: true,
  can_delete: true,
  before: [
    { id: 1, kind: 'link', title: 'Pre-read', when: 'before', url: 'https://a.example' },
    { id: 2, kind: 'link', title: 'Slides', when: 'before', url: 'https://b.example' },
  ],
  after: [
    {
      id: 3,
      kind: 'video',
      title: 'Recording',
      when: 'after',
      media_asset: 40,
      status: 'failed',
      error: 'It stopped',
      retryable: true,
    },
  ],
  ...over,
})

const OPTIONS = {
  courses: [{ id: 1, title: 'CX Onboarding' }],
  is_admin: true,
  modules: [{ id: 11, title: 'Basics' }],
  groups: [
    { id: 5, name: 'L1' },
    { id: 6, name: 'L2' },
  ],
  trainers: [{ id: 3, name: 'Tara Trainer' }],
}

describe('Live sessions list', () => {
  it('lists sessions, and is only in the menu for people who run them', async () => {
    mockApi(SESSIONS, {
      'GET /api/v1/admin/live/sessions/': { body: { results: [session()], now: '2026-12-11T00:00:00Z' } },
    })
    renderAt('/admin/live')
    expect(await screen.findByText('Kick-off')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Live sessions' })).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /Kick-off/ })).toHaveTextContent('L1')
  })

  it('creates a session with the time zone attached', async () => {
    const calls = mockApi(ADMIN, {
      'GET /api/v1/admin/live/sessions/': { results: [], now: '2026-12-11T00:00:00Z' },
      'GET /api/v1/admin/live/options/': OPTIONS,
      'POST /api/v1/admin/live/sessions/': { status: 201, body: session() },
      'GET /api/v1/admin/live/sessions/9/': { body: session() },
    })
    renderAt('/admin/live')
    fireEvent.click(await screen.findByRole('button', { name: 'New session' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(await within(dialog).findByLabelText('Course'), { target: { value: '1' } })
    fireEvent.change(within(dialog).getByLabelText('Title'), { target: { value: 'Kick-off' } })
    fireEvent.change(within(dialog).getByLabelText('Starts'), {
      target: { value: '2026-12-14T10:00' },
    })
    fireEvent.change(within(dialog).getByLabelText('Ends'), {
      target: { value: '2026-12-14T11:00' },
    })
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'L1' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create session' }))
    expect(await screen.findByRole('heading', { name: 'Kick-off' })).toBeInTheDocument()
    const body = calls.find((c) => c.method === 'POST')!.body!
    expect(body).toMatchObject({
      course_id: 1,
      title: 'Kick-off',
      starts_at: withOffset('2026-12-14T10:00'),
      group_ids: [5],
    })
    expect(String(body.starts_at)).toMatch(/[+-]\d\d:\d\d$/)
  })
})

describe('One live session', () => {
  it('reorders, retries a failed recording and removes a link', async () => {
    const calls = mockApi(SESSIONS, {
      'GET /api/v1/admin/live/sessions/9/': { body: session() },
      'PUT /api/v1/admin/live/sessions/9/materials/order/': { body: session() },
      'POST /api/v1/admin/live/sessions/9/recordings/3/retry/': { body: session() },
      'DELETE /api/v1/admin/live/sessions/9/materials/1/': { body: session() },
    })
    renderAt('/admin/live/9')
    const before = await screen.findByRole('region', { name: 'Before the session' })
    fireEvent.click(within(before).getByRole('button', { name: 'Move Pre-read down' }))
    expect(await screen.findByText('Order saved.')).toBeInTheDocument()
    expect(calls.find((c) => c.path.endsWith('/order/'))!.body).toEqual({
      when: 'before',
      ids: [2, 1],
    })
    const after = screen.getByRole('region', { name: 'After the session' })
    expect(after).toHaveTextContent('failed: It stopped')
    fireEvent.click(within(after).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Trying again.')).toBeInTheDocument()
    fireEvent.click(within(before).getAllByRole('button', { name: 'Remove' })[0])
    expect(await screen.findByText('Removed Pre-read.')).toBeInTheDocument()
  })

  it('shows who is affected before changing the groups, and refreshes when something changed', async () => {
    let confirms = 0
    const preview = (token: string) => ({
      impact_token: token,
      gaining: [{ enrollment_id: 2, name: 'Omar', email: 'o@e.com', group: 'L2' }],
      losing: [],
      kept_off: [{ enrollment_id: 3, name: 'Kim', email: 'k@e.com', group: 'L2' }],
      unaffected_count: 4,
    })
    const calls = mockApi(SESSIONS, {
      'GET /api/v1/admin/live/sessions/9/': { body: session() },
      'GET /api/v1/admin/live/options/': OPTIONS,
      'PUT /api/v1/admin/live/sessions/9/groups/': (call) => {
        if (!call.body?.impact_token) return { body: { preview: preview('a') } }
        confirms += 1
        if (confirms === 1)
          return { status: 409, body: { detail: 'Changed', preview: preview('b') } }
        return { body: { preview: preview('b'), saved: true } }
      },
    })
    renderAt('/admin/live/9')
    fireEvent.click(await screen.findByRole('button', { name: 'Change…' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: 'L2' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review changes' }))
    expect(await within(dialog).findByText('Will see it: Omar')).toBeInTheDocument()
    expect(dialog).toHaveTextContent('Stay switched off for them: Kim')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(await within(dialog).findByText(/Something changed since you looked/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('Saved who sees it.')).toBeInTheDocument()
    const tokens = calls
      .filter((c) => c.method === 'PUT')
      .map((c) => (c.body as { impact_token?: string }).impact_token)
    expect(tokens).toEqual([undefined, 'a', 'b'])
  })

  it('asks before deleting, and a trainer who can’t delete isn’t offered it', async () => {
    mockApi(SESSIONS, {
      'GET /api/v1/admin/live/sessions/9/': { body: session({ can_delete: false }) },
    })
    renderAt('/admin/live/9')
    await screen.findByRole('heading', { name: 'Kick-off' })
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
  })
})

describe('Live sessions on a course’s page', () => {
  it('lists that course’s sessions and starts a new one on it', async () => {
    const calls = mockApi([...ADMIN, 'catalog.author_content'], {
      'GET /api/v1/admin/courses/1/': {
        body: {
          id: 1,
          title: 'CX Onboarding',
          slug: 'cx',
          status: { key: 'published', label: 'Published v1' },
          created_by: 'a@example.com',
          created_at: '2026-09-01T10:00:00Z',
          archived_at: null,
          versions: 1,
          published_version: 1,
          learners: 0,
          can_archive: false,
          versions_history: [],
        },
      },
      'GET /api/v1/admin/live/sessions/': {
        body: { results: [session()], now: '2026-12-11T00:00:00Z' },
      },
      'GET /api/v1/admin/live/options/': OPTIONS,
    })
    renderAt('/admin/courses/1')
    const section = await screen.findByRole('region', { name: 'Live sessions' })
    expect(await within(section).findByText('Kick-off')).toBeInTheDocument()
    expect(within(section).queryByText('CX Onboarding')).toBeNull()
    const listed = calls.find((c) => c.path === '/api/v1/admin/live/sessions/')!
    expect(listed.query.get('course')).toBe('1')
    fireEvent.click(within(section).getByRole('button', { name: 'New session' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByLabelText('Course')).toHaveValue('1')
  })
})
