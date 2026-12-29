import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { mockApi, page, renderAt, type Call } from './testHelpers'

afterEach(() => vi.unstubAllGlobals())

const ENROLL = ['enrollment.manage_enrollments']
const LIST = '/api/v1/admin/enrollments/'
const SETS = [
  { id: 11, title: 'Set A' },
  { id: 12, title: 'Set B' },
]
const MODULES = [
  { id: 1, title: 'Basics', lessons: [{ id: 10, title: 'Intro' }] },
  { id: 2, title: 'Assessment', lessons: SETS },
]
const row = (over: object = {}) => ({
  id: 31,
  user: { id: 4, name: 'Lea Learner', email: 'lea@e.com' },
  course: { id: 1, title: 'Networking', archived: false },
  version: { id: 10, number: 1, latest_number: 1, older: false },
  program: null,
  mentor: null,
  modules: { enabled: 2, total: 2 },
  lessons: { enabled: 3, total: 3 },
  state: 'active',
  source: 'manual',
  enrolled_at: '2026-10-01T10:00:00Z',
  withdrawn_at: null,
  withdrawn_reason: '',
  ...over,
})

function api(rows: object[], extra: Record<string, unknown> = {}, modules: object[] = MODULES) {
  return mockApi(ENROLL, {
    [`GET ${LIST}`]: page(rows),
    [`GET ${LIST}options/`]: {
      courses: [{ id: 1, title: 'Networking', modules }],
      programs: [],
      mentors: [],
    },
    ...extra,
  })
}

const bodies = (calls: Call[], method: string, suffix: string) =>
  calls.filter((c) => c.method === method && c.path.endsWith(suffix)).map((c) => c.body)

/** One module's or lesson's standing, as the server sends it. */
const part = (id: number, title: string, over: object = {}) => ({
  id,
  title,
  enabled: true,
  group_says: 'on',
  own: null,
  state: 'on',
  ...over,
})

describe('enrolling with a set', () => {
  async function open(modules?: object[]) {
    const calls = api(
      [],
      {
        [`GET ${LIST}people/`]: {
          results: [{ id: 4, name: 'Lea Learner', email: 'lea@e.com', on_course: false }],
        },
        [`POST ${LIST}`]: {
          results: [{ user: { id: 4, name: 'Lea Learner', email: '' }, outcome: 'enrolled' }],
        },
      },
      modules,
    )
    renderAt('/admin/enrollments')
    fireEvent.click(await screen.findByRole('button', { name: 'Enroll people' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(within(dialog).getByLabelText('Course'), { target: { value: '1' } })
    fireEvent.click(await within(dialog).findByRole('checkbox', { name: /Lea Learner/ }))
    return { calls, dialog }
  }
  const enroll = (dialog: HTMLElement) =>
    fireEvent.click(within(dialog).getByRole('button', { name: /^Enroll 1 person/ }))

  it('sends the lessons switched off, and not the modules when all are on', async () => {
    const { calls, dialog } = await open()
    fireEvent.click(within(dialog).getByLabelText('Set B'))
    expect(within(dialog).getByLabelText('Lessons in Assessment')).toHaveTextContent('1 off')
    enroll(dialog)
    await screen.findByText('Enrollment finished')
    const body = bodies(calls, 'POST', '/enrollments/')[0]
    expect(body).toMatchObject({ course_id: 1, off_lesson_ids: [12] })
    expect(body).not.toHaveProperty('module_ids')
  })

  it('sends nothing about lessons when they are left alone', async () => {
    const { calls, dialog } = await open()
    enroll(dialog)
    await screen.findByText('Enrollment finished')
    expect(bodies(calls, 'POST', '/enrollments/')[0]).not.toHaveProperty('off_lesson_ids')
  })

  it('offers the lessons of a course with a single module', async () => {
    const { dialog } = await open([MODULES[1]])
    expect(within(dialog).getByLabelText('Set A')).toBeChecked()
  })
})

describe('one person', () => {
  it('switches a lesson off for them, keeping their other settings', async () => {
    const calls = api([row()], {
      [`GET ${LIST}31/modules/`]: {
        active: true,
        modules: [
          { ...part(1, 'Basics'), lessons: [part(10, 'Intro')] },
          {
            ...part(2, 'Assessment'),
            lessons: [
              part(11, 'Set A', { own: 'off', enabled: false, state: 'off' }),
              part(12, 'Set B'),
            ],
          },
        ],
      },
      [`PUT ${LIST}31/modules/`]: { preview: { impact_token: 'tok', modules: [] } },
    })
    renderAt('/admin/enrollments')
    fireEvent.click(await screen.findByRole('button', { name: /^Modules for / }))
    const dialog = await screen.findByRole('dialog')
    // Open from the start as a lesson is off; a module of one lesson has nothing to unfold.
    const lessons = await within(dialog).findByLabelText('Lessons in Assessment')
    expect(lessons.closest('details')).toHaveAttribute('open')
    expect(within(dialog).queryByLabelText('Lessons in Basics')).not.toBeInTheDocument()
    // In no group: say so, rather than "follow group".
    expect(within(dialog).getByLabelText('Basics')).toHaveTextContent('Default (on)')
    fireEvent.change(within(dialog).getByLabelText('Assessment'), { target: { value: 'off' } })
    expect(within(dialog).queryByLabelText('Set B')).not.toBeInTheDocument()
    fireEvent.change(within(dialog).getByLabelText('Assessment'), { target: { value: 'group' } })
    fireEvent.change(within(dialog).getByLabelText('Set B'), { target: { value: 'off' } })
    expect(within(dialog).getByLabelText('Lessons in Assessment')).toHaveTextContent(
      '2 lessons · 2 off',
    )
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review changes' }))
    await within(dialog).findByRole('button', { name: 'Confirm' })
    expect(bodies(calls, 'PUT', '/31/modules/')[0]).toEqual({
      overrides: {},
      lesson_overrides: { 11: 'off', 12: 'off' },
    })
  })

  it('counts the lessons that are off in the list, and only then', async () => {
    api([row({ lessons: { enabled: 1, total: 3 } }), row({ id: 32, user: { id: 5, name: 'Ola' } })])
    renderAt('/admin/enrollments')
    expect((await screen.findByText('Lea Learner')).closest('tr')).toHaveTextContent('2 lessons off')
    expect(screen.getByText('Ola').closest('tr')).not.toHaveTextContent('lessons off')
  })
})

describe('several people', () => {
  it('switches a lesson on for all, and says when its module is off', async () => {
    const state = (id: number, title: string, over: object = {}) => ({
      id,
      title,
      status: 'enabled',
      on: 2,
      off: 0,
      held: 0,
      missing: 0,
      own_on: 0,
      own_off: 0,
      missing_in: [],
      group_off: [],
      ...over,
    })
    const calls = api([row(), row({ id: 32, user: { id: 5, name: 'Ola', email: 'o@e.com' } })], {
      [`GET ${LIST}bulk/modules/`]: {
        course: { id: 1, title: 'Networking' },
        people: 2,
        withdrawn: 0,
        modules: [
          {
            ...state(2, 'Assessment'),
            lessons: [state(11, 'Set A', { status: 'mixed', on: 1, off: 1 }), state(12, 'Set B')],
          },
        ],
      },
      [`POST ${LIST}bulk/modules/`]: {
        preview: {
          impact_token: 'tok',
          blocked: [],
          people: [],
          modules: [
            {
              id: 11,
              title: 'Assessment › Set A',
              action: 'on',
              gaining: 1,
              already: 0,
              held: 0,
              module_off: 1,
              replacing_own: 0,
              keeping_own: 0,
            },
          ],
        },
      },
    })
    renderAt('/admin/enrollments')
    await screen.findByText('Lea Learner')
    for (const box of screen.getAllByRole('checkbox', { name: /^Select (Lea|Ola)/ }))
      fireEvent.click(box)
    fireEvent.click(screen.getByRole('button', { name: /^Modules(…)?$/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(await within(dialog).findByLabelText('Set A'), { target: { value: 'on' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review changes' }))
    await waitFor(() =>
      expect(dialog).toHaveTextContent('1 person won’t see it yet: its module is off for them.'),
    )
    expect(bodies(calls, 'POST', '/bulk/modules/')[0]).toEqual({
      enrollment_ids: [31, 32],
      changes: { 11: 'on' },
    })
  })
})

describe('moving to a new version', () => {
  it('offers a new lesson, and leaves alone what the group has off', async () => {
    const lesson = (id: number, title: string, status: string, group_off = false) => ({
      id,
      title,
      status,
      enabled: status === 'new' && !group_off,
      group_off,
    })
    const calls = api([row({ version: { id: 10, number: 1, latest_number: 2, older: true } })], {
      [`POST ${LIST}31/migration/`]: {
        blockers: [],
        can_apply: true,
        from: { id: 10, number: 1 },
        to: { id: 20, number: 2 },
        modules: [
          {
            id: 2,
            title: 'Assessment',
            status: 'on',
            enabled: true,
            lessons: [
              lesson(12, 'Set B', 'off'),
              lesson(13, 'Set C', 'new'),
              lesson(14, 'Set D', 'new', true),
            ],
          },
        ],
        lessons: [],
      },
    })
    renderAt('/admin/enrollments')
    fireEvent.click(await screen.findByRole('button', { name: /^Move Lea/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByLabelText('Give them Assessment › Set C'))
    await waitFor(() =>
      expect(bodies(calls, 'POST', '/migration/').at(-1)).toEqual({
        carry: [],
        new_modules_off: [13],
      }),
    )
    expect(await within(dialog).findByText('Assessment › Set D')).toBeInTheDocument()
    expect(dialog).toHaveTextContent('new, and off for their group')
    expect(within(dialog).queryByLabelText('Give them Assessment › Set D')).not.toBeInTheDocument()
    expect(dialog).toHaveTextContent('Assessment › Set B · stays off')
  })
})
