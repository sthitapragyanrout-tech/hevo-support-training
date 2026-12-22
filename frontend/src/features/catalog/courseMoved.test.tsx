import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { mockLearnerApi } from './testApi'
import { useProgress } from './useProgress'

afterEach(() => vi.unstubAllGlobals())

function Where() {
  return <output data-testid="where">{useLocation().pathname}</output>
}

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <AuthProvider>
        <App />
        <Where />
      </AuthProvider>
    </MemoryRouter>,
  )
}

/** The learner API, with version 1 left behind for version 12 (unless `movedTo` is null). */
function api(movedTo: unknown, options: Parameters<typeof mockLearnerApi>[0] = {}) {
  const mock = mockLearnerApi(options)
  const inner = globalThis.fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith('/api/v1/progress/courses/1/moved/')) {
        asked.push(url)
        return { ok: true, status: 200, statusText: 'x', json: async () => ({ moved_to: movedTo }) }
      }
      return inner(url, init)
    }),
  )
  return { ...mock, asked }
}

const REFUSED = {
  'POST /api/v1/progress/activities/1/start/': {
    status: 404,
    detail: 'That activity isn’t available.',
  },
}

/** Do something the old version refuses. */
async function touch() {
  await waitFor(() => expect(screen.getByRole('button', { name: 'I’ve read this' })).toBeEnabled())
  await act(async () => {
    fireEvent.click(screen.getByRole('link', { name: /Open reading/ }))
  })
}

describe('A course page left open while its learner is moved', () => {
  it('says the course was updated and links to the same lesson in it', async () => {
    const { asked } = api({ version_id: 12, lesson_id: 34 }, { fail: REFUSED })
    renderAt('/courses/1/lessons/3')
    await touch()
    const dialog = await screen.findByRole('dialog', { name: 'This course has been updated' })
    expect(asked).toEqual(['/api/v1/progress/courses/1/moved/?lesson=3'])
    fireEvent.click(within(dialog).getByRole('link', { name: 'Open the updated course' }))
    expect(screen.getByTestId('where')).toHaveTextContent('/courses/12/lessons/34')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('can be put aside, leaving a bar that still says so', async () => {
    api({ version_id: 12, lesson_id: null }, { fail: REFUSED })
    renderAt('/courses/1/lessons/3')
    await touch()
    fireEvent.click(await screen.findByRole('button', { name: 'Stay on this page' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('note')).toHaveTextContent('Nothing more is saved on this page.')
    expect(screen.queryByRole('alert')).toBeNull() // no "try again" beside it
    // No such lesson there: to the course itself.
    expect(screen.getByRole('link', { name: 'Open the updated course' })).toHaveAttribute(
      'href',
      '/courses/12',
    )
  })

  it('an old address goes straight to the course as it is now', async () => {
    api({ version_id: 12, lesson_id: 34 }, { courseStatus: 404 })
    renderAt('/courses/1/lessons/3')
    await waitFor(() =>
      expect(screen.getByTestId('where')).toHaveTextContent('/courses/12/lessons/34'),
    )
  })

  it('says nothing of an update to someone who was not moved', async () => {
    const { asked } = api(null, { fail: REFUSED })
    renderAt('/courses/1/lessons/3')
    await touch()
    expect(await screen.findByRole('alert')).toHaveTextContent('That activity isn’t available.')
    expect(asked).toHaveLength(1)
    expect(screen.queryByText(/has been updated/)).toBeNull()
  })

  it('still says "Course not found" when there is nowhere to go', async () => {
    api(null, { courseStatus: 404 })
    renderAt('/courses/1')
    expect(await screen.findByRole('heading', { name: 'Course not found' })).toBeInTheDocument()
  })

  it('leaves the old version’s errors behind with it', async () => {
    mockLearnerApi()
    const { result, rerender } = renderHook(({ id }) => useProgress(id), {
      initialProps: { id: 99 }, // refused: the version they left
    })
    await waitFor(() => expect(result.current.error).toMatch(/couldn’t load your progress/))
    rerender({ id: 1 })
    expect(result.current.error).toBeNull()
    await waitFor(() => expect(result.current.available).toBe(true))
    expect(result.current.error).toBeNull()
  })
})
