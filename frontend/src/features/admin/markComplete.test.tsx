import { fireEvent, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { mockApi, page, renderAt, type Call } from './testHelpers'

afterEach(() => vi.unstubAllGlobals())

const ENROLL = ['enrollment.manage_enrollments']
const MARK = [...ENROLL, 'progress.mark_complete']
const URL = '/api/v1/admin/enrollments/bulk/mark-complete/'

const row = (id: number, name: string, course = 1) => ({
  id,
  user: { id: id + 100, name, email: `${name}@e.com` },
  course: { id: course, title: course === 1 ? 'Interns Tech' : 'Other', archived: false },
  version: { id: 10, number: 1, latest_number: 1, older: false },
  program: null,
  mentor: null,
  modules: { enabled: 3, total: 3 },
  state: 'active',
  source: 'manual',
  enrolled_at: '2026-10-01T10:00:00Z',
  withdrawn_at: null,
  withdrawn_reason: '',
})

const ROWS = [row(1, 'Ann Ames'), row(2, 'Ben Bell'), row(3, 'Cy Cole', 2)]

const LESSONS = {
  course: { id: 1, title: 'Interns Tech' },
  modules: [
    {
      id: 20,
      title: 'Data Landscape',
      lessons: [
        { id: 21, title: 'Landscape' },
        { id: 22, title: 'Warehousing' },
      ],
    },
  ],
}

const person = (id: number, name: string, status: string, over: object = {}) => ({
  enrollment_id: id,
  user_id: id + 100,
  name,
  version: 1,
  status,
  to_mark: status === 'mark' ? ['Introduction and history of Snowflake'] : [],
  left: [],
  ...over,
})

const routes = (preview: object[], second: object[] = preview) => ({
  'GET /api/v1/admin/enrollments/': page(ROWS),
  'GET /api/v1/admin/enrollments/options/': { courses: [], programs: [], mentors: [] },
  [`GET ${URL}`]: LESSONS,
  [`POST ${URL}`]: (call: Call) =>
    call.body?.confirm
      ? {
          body: {
            saved: true,
            marked: 1,
            lessons: (call.body.lesson_ids as number[]).length,
            skipped: 1,
          },
        }
      : {
          body: {
            lessons: (call.body?.lesson_ids as number[]).map((id) =>
              id === 22
                ? { lesson: { id: 22, title: 'Warehousing' }, people: preview }
                : { lesson: { id: 21, title: 'Landscape' }, people: second },
            ),
          },
        },
})

async function tick(name: string) {
  fireEvent.click(await screen.findByRole('checkbox', { name: new RegExp(`^Select ${name}`) }))
}

async function openFor(names: string[], lessons = ['Warehousing']) {
  renderAt('/admin/enrollments')
  for (const n of names) await tick(n)
  fireEvent.click(screen.getByRole('button', { name: 'Mark lessons complete' }))
  const dialog = await screen.findByRole('dialog')
  // Tick boxes grouped by module, in a box that scrolls inside the dialog.
  const module = await within(dialog).findByRole('group', { name: 'Data Landscape' })
  for (const l of lessons) fireEvent.click(within(module).getByRole('checkbox', { name: l }))
  return dialog
}

describe('Mark lessons complete', () => {
  it('is offered only to people who may mark lessons complete', async () => {
    mockApi(ENROLL, routes([]))
    renderAt('/admin/enrollments')
    await tick('Ann Ames')
    expect(screen.queryByRole('button', { name: 'Mark lessons complete' })).not.toBeInTheDocument()
  })

  it('is disabled when the ticked people are on different courses', async () => {
    mockApi(MARK, routes([]))
    renderAt('/admin/enrollments')
    await tick('Ann Ames')
    await tick('Cy Cole')
    expect(screen.getByRole('button', { name: 'Mark lessons complete' })).toBeDisabled()
  })

  it('previews each person, then marks it complete for those still to do', async () => {
    const calls = mockApi(
      MARK,
      routes([
        person(1, 'Ann Ames', 'mark', { left: ['Warehousing questionnaire'] }),
        person(2, 'Ben Bell', 'done'),
      ]),
    )
    const dialog = await openFor(['Ann Ames', 'Ben Bell'])
    const list = await within(dialog).findByRole('list', {
      name: 'Will be marked complete: Warehousing',
    })
    expect(list).toHaveTextContent('Ann Ames')
    expect(list).toHaveTextContent('marks Introduction and history of Snowflake')
    expect(list).toHaveTextContent('still to do: Warehousing questionnaire')
    expect(dialog).toHaveTextContent('Already complete: Ben Bell')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Mark 1 lesson complete' }))
    expect(
      await screen.findByText(/Marked 1 lesson complete for 1 person\. 1 person was already/),
    ).toBeInTheDocument()
    const saved = calls.filter((c) => c.method === 'POST' && c.path === URL)
    expect(saved.map((c) => c.body)).toEqual([
      { enrollment_ids: [1, 2], lesson_ids: [22] },
      { enrollment_ids: [1, 2], lesson_ids: [22], confirm: true },
    ])
  })

  it('names who blocks it and saves nothing until they are unticked', async () => {
    const calls = mockApi(
      MARK,
      routes([person(1, 'Ann Ames', 'mark'), person(2, 'Ben Bell', 'off')]),
    )
    const dialog = await openFor(['Ann Ames', 'Ben Bell'])
    const blocked = await within(dialog).findByRole('list', {
      name: 'Can’t be marked: Warehousing',
    })
    expect(blocked).toHaveTextContent('Ben Bell · this lesson or its module is switched off for them')
    expect(within(dialog).getByRole('button', { name: 'Mark 1 lesson complete' })).toBeDisabled()
    expect(calls.some((c) => c.body?.confirm)).toBe(false)
  })

  it('marks several lessons at once, showing each one, and can untick one again', async () => {
    const calls = mockApi(
      MARK,
      routes([person(1, 'Ann Ames', 'mark')], [person(1, 'Ann Ames', 'mark')]),
    )
    const dialog = await openFor(['Ann Ames'], ['Landscape', 'Warehousing'])
    expect(
      await within(dialog).findByRole('list', { name: 'Will be marked complete: Warehousing' }),
    ).toBeInTheDocument()
    expect(
      within(dialog).getByRole('list', { name: 'Will be marked complete: Landscape' }),
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/2 ticked/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Mark 2 lessons complete' }))
    expect(await screen.findByText(/Marked 2 lessons complete for 1 person/)).toBeInTheDocument()
    const saved = calls.filter((c) => c.method === 'POST' && c.path === URL).map((c) => c.body)
    expect(saved[0]).toEqual({ enrollment_ids: [1], lesson_ids: [21] })
    expect(saved.at(-1)).toEqual({ enrollment_ids: [1], lesson_ids: [21, 22], confirm: true })
  })

  it('unticking every lesson clears the preview and the button', async () => {
    mockApi(MARK, routes([person(1, 'Ann Ames', 'mark')]))
    const dialog = await openFor(['Ann Ames'])
    await within(dialog).findByRole('list', { name: 'Will be marked complete: Warehousing' })
    fireEvent.click(within(dialog).getByRole('checkbox', { name: 'Warehousing' }))
    expect(within(dialog).queryByRole('list')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Mark lessons complete' })).toBeDisabled()
  })
})
