import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { mockApi, user } from '../admin/testHelpers'

afterEach(() => vi.unstubAllGlobals())

const SIGNED_OUT = {
  status: 403,
  body: { detail: 'Authentication credentials were not provided.', signed_out: true },
}

function Where() {
  const location = useLocation()
  return <output data-testid="where">{location.pathname + location.hash}</output>
}

function renderAt(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <AuthProvider>
        <App />
        <Where />
      </AuthProvider>
    </MemoryRouter>,
  )
}

const where = () => screen.getByTestId('where').textContent

async function signIn() {
  fireEvent.change(await screen.findByLabelText('Email or username'), { target: { value: 'x' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

/** The session ends on the first header-bell request; later ones are fine. */
function sessionEndsOnce(nextUserId: number) {
  let bell = 0
  mockApi([], {
    'GET /api/v1/notifications/unread-count/': () =>
      ++bell === 1 ? SIGNED_OUT : { body: { unread_count: 0 } },
    'POST /api/v1/auth/login/': { body: { user: user([], { id: nextUserId }) } },
  })
}

describe('Where signing in takes you', () => {
  it('after pressing Log out, the next person starts on the home page', async () => {
    mockApi([], {
      'POST /api/v1/auth/logout/': { body: {} },
      'POST /api/v1/auth/login/': { body: { user: user([], { id: 2 }) } },
    })
    renderAt('/courses/1/lessons/7')
    fireEvent.click(await screen.findByRole('button', { name: 'Account menu' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Log out' }))
    await signIn()
    await waitFor(() => expect(where()).toBe('/'))
  })

  it('after a session runs out, the same person goes back to where they were', async () => {
    sessionEndsOnce(1)
    renderAt('/admin/not-a-real-page#somewhere')
    await signIn()
    await waitFor(() => expect(where()).toBe('/admin/not-a-real-page#somewhere'))
  })

  it('after a session runs out, someone else starts on the home page', async () => {
    sessionEndsOnce(2)
    renderAt('/admin/not-a-real-page#somewhere')
    await signIn()
    await waitFor(() => expect(where()).toBe('/'))
  })
})
