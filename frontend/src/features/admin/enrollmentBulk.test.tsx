import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { mockApi, page, renderAt, type Call } from './testHelpers'

afterEach(() => vi.unstubAllGlobals())

const ENROLL = ['enrollment.manage_enrollments']
const OPTIONS = {
  courses: [{ id: 1, title: 'CX Onboarding', modules: [] }],
  programs: [],
  mentors: [
    { id: 9, name: 'Mia Mentor', email: 'mia@e.com' },
    { id: 4, name: 'Lea Learner', email: 'lea@e.com' },
  ],
}

const row = (id: number, name: string, over: object = {}) => ({
  id,
  user: { id: id + 100, name, email: `${name}@e.com` },
  course: { id: 1, title: 'CX Onboarding', archived: false },
  version: { id: 10, number: 1, latest_number: 1, older: false },
  program: null,
  mentor: null,
  modules: { enabled: 3, total: 3 },
  state: 'active',
  source: 'manual',
  enrolled_at: '2026-10-01T10:00:00Z',
  withdrawn_at: null,
  withdrawn_reason: '',
  ...over,
})

const ROWS = [
  row(1, 'Ann Ames', { user: { id: 4, name: 'Lea Learner', email: 'lea@e.com' } }),
  row(2, 'Ben Bell'),
  row(3, 'Cy Cole', { state: 'withdrawn', withdrawn_at: '2026-11-01T10:00:00Z' }),
]

const routes = (extra: Record<string, unknown> = {}) => ({
  'GET /api/v1/admin/enrollments/': page(ROWS),
  'GET /api/v1/admin/enrollments/options/': OPTIONS,
  ...extra,
})

const posts = (calls: Call[], suffix: string) =>
  calls.filter((c) => c.method === 'POST' && c.path.endsWith(suffix))

async function tick(name: string) {
  fireEvent.click(await screen.findByRole('checkbox', { name: new RegExp(`^Select ${name}`) }))
}

describe('selecting rows', () => {
  it('shows the bar only while rows are ticked, and never offers withdrawn rows', async () => {
    mockApi(ENROLL, routes())
    renderAt('/admin/enrollments')
    await screen.findByText('Ben Bell')
    expect(screen.queryByRole('region', { name: 'Selected enrollments' })).not.toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /^Select Cy Cole/ })).not.toBeInTheDocument()
    await tick('Ben Bell')
    const bar = screen.getByRole('region', { name: 'Selected enrollments' })
    expect(bar).toHaveTextContent('1 selected')
    fireEvent.click(within(bar).getByRole('button', { name: 'Clear' }))
    expect(screen.queryByRole('region', { name: 'Selected enrollments' })).not.toBeInTheDocument()
  })

  it('selects every active row on the page, and a filter change clears the selection', async () => {
    mockApi(ENROLL, routes())
    renderAt('/admin/enrollments')
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Select all on this page' }))
    expect(screen.getByRole('region', { name: 'Selected enrollments' })).toHaveTextContent(
      '2 selected',
    )
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'all' } })
    await waitFor(() =>
      expect(
        screen.queryByRole('region', { name: 'Selected enrollments' }),
      ).not.toBeInTheDocument(),
    )
  })

  it('puts the common actions on icons and the rest behind the three dots', async () => {
    mockApi(ENROLL, routes())
    renderAt('/admin/enrollments')
    const ben = (await screen.findByText('Ben Bell')).closest('tr')!
    expect(
      within(ben)
        .getAllByRole('button')
        .map((b) => b.getAttribute('aria-label')),
    ).toEqual([
      'Mentor for Ben Bell',
      'Start date for Ben Bell',
      'Modules for Ben Bell',
      expect.stringMatching(/^More for Ben Bell/),
    ])
    fireEvent.click(within(ben).getByRole('button', { name: /^More for / }))
    const panel = await screen.findByRole('dialog', { name: 'Manage Ben Bell' })
    const items = within(panel)
      .getAllByRole('listitem')
      .map((i) => i.querySelector('strong')?.textContent)
    expect(items).toEqual(['Group', 'Sessions', 'Withdraw'])
  })
})

describe('bulk mentor', () => {
  it('sends the ticked rows, leaves the learners out of the mentor list, and clears after', async () => {
    const calls = mockApi(
      ENROLL,
      routes({ 'POST /api/v1/admin/enrollments/bulk/mentor/': { enrollments: [] } }),
    )
    renderAt('/admin/enrollments')
    await tick('Lea Learner')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Mentor' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Mentor for 2 people')
    expect(dialog).toHaveTextContent('nothing is changed for anyone')
    const options = within(dialog)
      .getAllByRole('option')
      .map((o) => o.textContent)
    expect(options).toEqual(['No mentor — shared pool', 'Mia Mentor']) // Lea is one of them
    fireEvent.change(within(dialog).getByLabelText('Mentor'), { target: { value: '9' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText('Mia Mentor is now the mentor for 2 people on CX Onboarding.'),
    ).toBeInTheDocument()
    expect(posts(calls, '/bulk/mentor/')[0].body).toEqual({ enrollment_ids: [1, 2], mentor_id: 9 })
    expect(screen.queryByRole('region', { name: 'Selected enrollments' })).not.toBeInTheDocument()
  })

  it('shows a refusal in the dialog and keeps the selection', async () => {
    mockApi(
      ENROLL,
      routes({
        'POST /api/v1/admin/enrollments/bulk/mentor/': {
          status: 409,
          body: { detail: 'Nothing was changed: Ben Bell is withdrawn.' },
        },
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Mentor' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Ben Bell is withdrawn')
    expect(screen.getByRole('region', { name: 'Selected enrollments' })).toBeInTheDocument()
  })
})

describe('bulk start date', () => {
  it('sends the ticked rows to the start-date endpoint', async () => {
    const calls = mockApi(
      ENROLL,
      routes({ 'POST /api/v1/admin/enrollments/start-date/': { enrollments: [] } }),
    )
    renderAt('/admin/enrollments')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Start date' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Start date for 1 person')
    fireEvent.change(within(dialog).getByLabelText('Start date'), {
      target: { value: '2026-12-14' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Start date set to .* for 1 person\./)).toBeInTheDocument()
    expect(posts(calls, '/enrollments/start-date/')[0].body).toEqual({
      starts_on: '2026-12-14',
      enrollment_ids: [2],
    })
  })
})

const STATES = {
  course: { id: 1, title: 'CX Onboarding' },
  people: 2,
  withdrawn: 0,
  modules: [
    {
      id: 101,
      title: 'Basics',
      status: 'enabled',
      on: 2,
      off: 0,
      held: 0,
      missing: 0,
      own_on: 0,
      own_off: 0,
      missing_in: [],
      group_off: [],
    },
    {
      id: 102,
      title: 'Pipelines',
      status: 'mixed',
      on: 1,
      off: 1,
      held: 0,
      missing: 0,
      own_on: 0,
      own_off: 1,
      missing_in: [],
      group_off: [{ group: 'L2', people: 1 }],
    },
    {
      id: 103,
      title: 'Advanced',
      status: 'enabled',
      on: 1,
      off: 0,
      held: 0,
      missing: 1,
      own_on: 0,
      own_off: 0,
      missing_in: [{ version: 1, people: 1 }],
      group_off: [],
    },
  ],
}

const PREVIEW = {
  impact_token: 'tok',
  modules: [
    {
      id: 102,
      title: 'Pipelines',
      action: 'on',
      gaining: 1,
      already: 1,
      held: 0,
      replacing_own: 1,
      keeping_own: 0,
    },
  ],
  people: [
    {
      enrollment_id: 1,
      name: 'Lea Learner',
      email: 'lea@e.com',
      modules: [
        {
          id: 102,
          title: 'Pipelines',
          group_says: 'on',
          own_before: 'off',
          own_after: 'on',
          before: 'off',
          after: 'on',
        },
      ],
    },
  ],
  blocked: [],
}

describe('bulk modules', () => {
  it('is offered only for people on one course', async () => {
    mockApi(
      ENROLL,
      routes({
        'GET /api/v1/admin/enrollments/': page([
          ...ROWS,
          row(4, 'Dee Dunn', { course: { id: 2, title: 'Billing basics', archived: false } }),
        ]),
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Ben Bell')
    expect(screen.getByRole('button', { name: 'Modules' })).toBeEnabled()
    await tick('Dee Dunn')
    expect(screen.getByRole('button', { name: 'Modules' })).toBeDisabled()
    expect(screen.getByText('Modules and lessons can be changed together only for one course')).toBeVisible()
  })

  it('shows how they stand, previews, warns about own settings, and saves', async () => {
    const calls = mockApi(
      ENROLL,
      routes({
        'GET /api/v1/admin/enrollments/bulk/modules/': STATES,
        'POST /api/v1/admin/enrollments/bulk/modules/': (call: Call) => ({
          body: call.body?.impact_token ? { saved: true, changed: 1 } : { preview: PREVIEW },
        }),
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Lea Learner')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Modules' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText('Mixed: on for 1, off for 1')).toBeInTheDocument()
    expect(dialog).toHaveTextContent('Group L2 says off (1)')
    expect(dialog).toHaveTextContent('They take precedence over group settings, now and later.')
    expect(within(dialog).getByLabelText('Advanced')).toBeDisabled() // not in v1 for one person
    expect(dialog).toHaveTextContent('Not in v1 for 1 person')
    const review = within(dialog).getByRole('button', { name: 'Review changes' })
    expect(review).toBeDisabled() // nothing changed yet
    fireEvent.change(within(dialog).getByLabelText('Pipelines'), { target: { value: 'on' } })
    fireEvent.click(review)
    expect(await within(dialog).findByText('Enable Pipelines')).toBeInTheDocument()
    expect(dialog).toHaveTextContent('1 already have it and get an Always on setting')
    expect(dialog).toHaveTextContent('1 person had their own Always off; it becomes Always on.')
    expect(dialog).toHaveTextContent('Lea Learner: Pipelines Always off → Always on')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(
      await screen.findByText('Module settings saved for 2 people on CX Onboarding.'),
    ).toBeInTheDocument()
    const sent = posts(calls, '/bulk/modules/')
    expect(sent[0].body).toEqual({ enrollment_ids: [1, 2], changes: { 102: 'on' } })
    expect(sent[1].body).toEqual({
      enrollment_ids: [1, 2],
      changes: { 102: 'on' },
      impact_token: 'tok',
    })
  })

  it('cannot confirm while a practice ticket blocks the change', async () => {
    mockApi(
      ENROLL,
      routes({
        'GET /api/v1/admin/enrollments/bulk/modules/': STATES,
        'POST /api/v1/admin/enrollments/bulk/modules/': {
          preview: {
            ...PREVIEW,
            modules: [
              {
                id: 101,
                title: 'Basics',
                action: 'off',
                losing: 2,
                already: 0,
                held: 0,
                replacing_own: 0,
                keeping_own: 0,
                with_work: [],
              },
            ],
            blocked: [
              { enrollment_id: 2, name: 'Ben Bell', email: 'ben@e.com', modules: ['Basics'] },
            ],
          },
        },
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Modules' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(await within(dialog).findByLabelText('Basics'), {
      target: { value: 'off' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Review changes' }))
    expect(await within(dialog).findByText(/Can’t apply/)).toBeInTheDocument()
    expect(dialog).toHaveTextContent('Ben Bell: Basics')
    expect(within(dialog).getByRole('button', { name: 'Confirm' })).toBeDisabled()
  })
})

describe('bulk move to newest', () => {
  it('shows who moves and who is left as they are, then moves the rest', async () => {
    const calls = mockApi(
      ENROLL,
      routes({
        'POST /api/v1/admin/enrollments/bulk/move/': (call: Call) =>
          (call.body as { targets?: object }).targets
            ? { body: { moved: 1, skipped: [], enrollments: [] } }
            : {
                body: {
                  people: [
                    {
                      id: 1,
                      name: 'Lea Learner',
                      course: 'CX Onboarding',
                      from: 1,
                      to: 3,
                      to_version_id: 30,
                      can_apply: true,
                      blockers: [],
                      counts: {},
                      losses: { redo: [], removed: [], lessons: [] },
                    },
                    {
                      id: 2,
                      name: 'Ben Bell',
                      course: 'CX Onboarding',
                      from: 3,
                      to: 3,
                      to_version_id: 30,
                      can_apply: false,
                      blockers: ['They are already on the newest version.'],
                      counts: null,
                      losses: { redo: [], removed: [], lessons: [] },
                    },
                  ],
                },
              },
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Lea Learner')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Move to newest' }))
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByText(/version 1 → 3/)).toBeInTheDocument()
    expect(dialog).toHaveTextContent('already on the newest version')
    expect(dialog).toHaveTextContent('Everything they have done comes along.')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Move 1 person' }))
    expect(await screen.findByText(/Moved 1 person to the newest version/)).toBeInTheDocument()
    expect(posts(calls, '/bulk/move/')[1].body).toEqual({
      enrollment_ids: [1],
      targets: { 1: 30 },
    })
  })

  it('says under each person what they would lose, before anything moves', async () => {
    const person = (id: number, name: string, losses: object) => ({
      id,
      name,
      course: 'CX Onboarding',
      from: 1,
      to: 3,
      to_version_id: 30,
      can_apply: true,
      blockers: [],
      counts: {},
      losses,
    })
    const calls = mockApi(
      ENROLL,
      routes({
        'POST /api/v1/admin/enrollments/bulk/move/': {
          body: {
            people: [
              person(1, 'Lea Learner', {
                redo: ['Set A'],
                removed: ['Old quiz'],
                lessons: ['DBMS'],
              }),
              person(2, 'Ben Bell', { redo: [], removed: [], lessons: [] }),
            ],
          },
        },
      }),
    )
    renderAt('/admin/enrollments')
    await tick('Lea Learner')
    await tick('Ben Bell')
    fireEvent.click(screen.getByRole('button', { name: 'Move to newest' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      await within(dialog).findByText(/1 person would not keep everything/),
    ).toBeInTheDocument()
    const [lea, ben] = within(
      within(dialog).getByRole('list', { name: 'Will be moved' }),
    ).getAllByRole('listitem')
    expect(lea).toHaveTextContent('Has to do again: “Set A”')
    expect(lea).toHaveTextContent('No longer complete: “DBMS”')
    expect(lea).toHaveTextContent('Done, but not in the new version: “Old quiz”')
    expect(ben).not.toHaveTextContent('again')
    expect(posts(calls, '/bulk/move/')).toHaveLength(1)
  })
})
