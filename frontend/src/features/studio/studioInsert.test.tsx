import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import type { AuthCourse, AuthNode } from './types'

const BASE = '/api/v1/authoring'

function node(
  id: number,
  kind: AuthNode['kind'],
  title: string,
  children: AuthNode[] = [],
): AuthNode {
  return {
    id,
    kind,
    title,
    slug: title.toLowerCase(),
    description: '',
    is_required: true,
    estimated_minutes: null,
    order: 0,
    activities: [],
    children,
  }
}

function course(modules: AuthNode[], editable = true): AuthCourse {
  return {
    id: 1,
    slug: 'cx',
    title: 'CX',
    status: { key: 'draft', label: 'Draft' },
    version: {
      number: 1,
      state: 'draft',
      published_at: null,
      submitted_at: null,
      submitted_by: null,
    },
    published_version: null,
    editable,
    actions: { start_draft: false, submit: true, publish: false, return_to_draft: false },
    tree: { id: 1, course_id: 1, version: 1, root: node(1, 'course', 'CX', modules) },
  }
}

const TWO_BY_TWO = () => [
  node(2, 'segment', 'Basics', [node(5, 'topic', 'Intro'), node(6, 'topic', 'Setup')]),
  node(3, 'segment', 'Advanced', [node(7, 'topic', 'Tuning')]),
]

interface Call {
  method: string
  path: string
  body: unknown
}

/** The server: GET returns the current tree; POST nodes/ inserts and returns the new item. */
function mockServer(start: AuthCourse) {
  let current = start
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = (init.method ?? 'GET').toUpperCase()
      const path = url.split('?')[0]
      const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body
      calls.push({ method, path, body })
      let status = 200
      let reply: unknown = { detail: 'Not found.' }
      if (path.includes('/auth/session/')) {
        reply = {
          authenticated: true,
          user: {
            id: 1,
            username: 'u',
            email: 'u@example.com',
            employee_id: null,
            must_change_password: false,
            roles: [],
            capabilities: ['catalog.author_content'],
          },
        }
      } else if (method === 'GET' && path === `${BASE}/courses/1/`) {
        reply = current
      } else if (method === 'GET' && path === `${BASE}/activity-types/`) {
        reply = []
      } else if (method === 'POST' && path === `${BASE}/courses/1/nodes/`) {
        const { parent, title, after_id } = body as {
          parent: number
          title: string
          after_id?: number | null
        }
        const root = current.tree!.root!
        const holder = parent === root.id ? root : root.children.find((m) => m.id === parent)!
        const made = node(99, parent === root.id ? 'segment' : 'topic', title)
        const slot = after_id == null ? 0 : holder.children.findIndex((c) => c.id === after_id) + 1
        holder.children.splice(slot, 0, made)
        current = { ...current }
        status = 201
        reply = made
      } else {
        status = 404
      }
      return { ok: status < 300, status, statusText: 'x', json: async () => reply }
    }),
  )
  return calls
}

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

async function outline() {
  return screen.findByRole('navigation', { name: 'Course outline' })
}

function names(tree: HTMLElement) {
  return within(tree)
    .getAllByRole('button')
    .filter((b) => b.hasAttribute('data-node-id'))
    .map((b) => b.textContent)
}

describe('inserting between items in the outline', () => {
  it('offers an insert point at the start and between items, each named for where it goes', async () => {
    mockServer(course(TWO_BY_TWO()))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    const inserts = within(tree)
      .getAllByRole('button', { name: /^Insert a / })
      .map((b) => b.getAttribute('aria-label'))
    expect(inserts).toEqual([
      'Insert a module at the start',
      'Insert a lesson at the start of Basics',
      'Insert a lesson after Intro',
      'Insert a module after Basics',
      'Insert a lesson at the start of Advanced',
    ])
    // After the last item the existing "Add" covers it.
    expect(within(tree).getByRole('button', { name: 'Add module' })).toBeInTheDocument()
  })

  it('the insert points sit in the tab order right after the item they follow', async () => {
    mockServer(course(TWO_BY_TWO()))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    const order = Array.from(tree.querySelectorAll('button'))
      .map((b) => b.getAttribute('aria-label') ?? b.textContent)
      .filter((name) => !name?.startsWith('Reorder')) // drag handles sit between too
    const intro = order.indexOf('Intro')
    expect(order[intro + 1]).toBe('Insert a lesson after Intro')
    expect(order[order.indexOf('Insert a lesson after Intro') + 1]).toBe('Setup')
  })

  it('sends after_id, puts the lesson in place, and moves focus to it', async () => {
    const calls = mockServer(course(TWO_BY_TWO()))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    fireEvent.click(within(tree).getByRole('button', { name: 'Insert a lesson after Intro' }))
    const input = within(tree).getByRole('textbox', { name: 'Insert a lesson after Intro' })
    fireEvent.change(input, { target: { value: 'Middle' } })
    fireEvent.submit(input.closest('form')!)

    await waitFor(() => expect(document.activeElement?.textContent).toBe('Middle'))
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      parent: 2,
      title: 'Middle',
      after_id: 5,
    })
    expect(names(tree)).toEqual(['Basics', 'Intro', 'Middle', 'Setup', 'Advanced', 'Tuning'])
    // The field closed; the insert point is back as a button.
    expect(within(tree).queryByRole('textbox', { name: /Insert/ })).not.toBeInTheDocument()
  })

  it('inserts a module first with after_id null', async () => {
    const calls = mockServer(course(TWO_BY_TWO()))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    fireEvent.click(within(tree).getByRole('button', { name: 'Insert a module at the start' }))
    const input = within(tree).getByRole('textbox', { name: 'Insert a module at the start' })
    fireEvent.change(input, { target: { value: 'Welcome' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(document.activeElement?.textContent).toBe('Welcome'))
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      parent: 1,
      title: 'Welcome',
      after_id: null,
    })
  })

  it('"Add" at the end still sends no after_id', async () => {
    const calls = mockServer(course(TWO_BY_TWO()))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    fireEvent.click(within(tree).getByRole('button', { name: 'Add module' }))
    const input = within(tree).getByRole('textbox', { name: 'Add module' })
    fireEvent.change(input, { target: { value: 'Last' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true))
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ parent: 1, title: 'Last' })
  })

  it('shows a server refusal under the field', async () => {
    mockServer(course(TWO_BY_TWO()))
    const fetchMock = vi.mocked(fetch)
    const real = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url, init) =>
      (init?.method ?? 'GET').toUpperCase() === 'POST'
        ? ({
            ok: false,
            status: 409,
            statusText: 'x',
            json: async () => ({ detail: 'This course is published and can’t be edited.' }),
          } as Response)
        : real(url, init),
    )
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    fireEvent.click(within(tree).getByRole('button', { name: 'Insert a lesson after Intro' }))
    const input = within(tree).getByRole('textbox', { name: 'Insert a lesson after Intro' })
    fireEvent.change(input, { target: { value: 'X' } })
    fireEvent.submit(input.closest('form')!)
    expect(await within(tree).findByRole('alert')).toHaveTextContent(/published/)
  })

  it('has no insert points when the version is not editable', async () => {
    mockServer(course(TWO_BY_TWO(), false))
    renderAt('/studio/courses/1/curriculum/5')
    const tree = await outline()
    expect(within(tree).queryByRole('button', { name: /^Insert/ })).not.toBeInTheDocument()
  })
})
