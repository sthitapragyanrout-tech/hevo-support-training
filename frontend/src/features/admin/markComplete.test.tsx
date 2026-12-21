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

const routes = (preview: object[]) => ({
  'GET /api/v1/admin/enrollments/': page(ROWS),
  'GET /api/v1/admin/enrollments/options/': { courses: [], programs: [], mentors: [] },
  [`GET ${URL}`]: LESSONS,
  [`POST ${URL}`]: (call: Call) =>
    call.body?.confirm
      ? { body: { saved: true, marked: 1, skipped: 1 } }
      : { body: { lesson: { id: 22, title: 'Warehousing' }, people: preview } },
})

async function tick(name: string) {
  fireEvent.click(await screen.findByRole('checkbox', { name: new RegExp(`^Select ${name}`) }))
}

async function openFor(names: string[]) {
  renderAt('/admin/enrollments')
  for (const n of names) await tick(n)
  fireEvent.click(screen.getByRole('button', { name: 'Mark lesson complete' }))
  const dialog = await screen.findByRole('dialog')
  // A list that scrolls inside the dialog, not a dropdown that covers the screen.
  expect(await within(dialog).findByRole('listbox', { name: 'Lesson' })).toHaveAttribute(
    'size',
    '10',
  )
  fireEvent.change(await within(dialog).findByLabelText('Lesson'), { target: { value: '22' } })
  return dialog
}

describe('Mark lesson complete', () => {
  it('is offered only to people who may mark lessons complete', async () => {
    mockApi(ENROLL, routes([]))
    renderAt('/admin/enrollments')
    await tick('Ann Ames')
    expect(screen.queryByRole('button', { name: 'Mark lesson complete' })).not.toBeInTheDocument()
  })

  it('is disabled when the ticked people are on different courses', async () => {
    mockApi(MARK, routes([]))
    renderAt('/admin/enrollments')
    await tick('Ann Ames')
    await tick('Cy Cole')
    expect(screen.getByRole('button', { name: 'Mark lesson complete' })).toBeDisabled()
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
    const list = await within(dialog).findByRole('list', { name: 'Will be marked complete' })
    expect(list).toHaveTextContent('Ann Ames')
    expect(list).toHaveTextContent('marks Introduction and history of Snowflake')
    expect(list).toHaveTextContent('still to do: Warehousing questionnaire')
    expect(dialog).toHaveTextContent('Already complete: Ben Bell')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Mark complete for 1 person' }))
    expect(
      await screen.findByText(/Marked the lesson complete for 1 person\. 1 person was already/),
    ).toBeInTheDocument()
    const saved = calls.filter((c) => c.method === 'POST' && c.path === URL)
    expect(saved.map((c) => c.body)).toEqual([
      { enrollment_ids: [1, 2], lesson_id: 22 },
      { enrollment_ids: [1, 2], lesson_id: 22, confirm: true },
    ])
  })

  it('names who blocks it and saves nothing until they are unticked', async () => {
    const calls = mockApi(
      MARK,
      routes([person(1, 'Ann Ames', 'mark'), person(2, 'Ben Bell', 'off')]),
    )
    const dialog = await openFor(['Ann Ames', 'Ben Bell'])
    const blocked = await within(dialog).findByRole('list', { name: 'Can’t be marked' })
    expect(blocked).toHaveTextContent('Ben Bell · this module is switched off for them')
    expect(
      within(dialog).getByRole('button', { name: 'Mark complete for 1 person' }),
    ).toBeDisabled()
    expect(calls.some((c) => c.body?.confirm)).toBe(false)
  })
})
