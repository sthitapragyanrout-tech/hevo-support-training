import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { mockApi, renderAt, user } from '../admin/testHelpers'

afterEach(() => vi.unstubAllGlobals())

const SIGNED_OUT = {
  status: 403,
  body: { detail: 'Authentication credentials were not provided.', signed_out: true },
}

function signIn(login = 'u', password = 'pw') {
  fireEvent.change(screen.getByLabelText('Email or username'), { target: { value: login } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
}

describe('When the session ends while the app is open', () => {
  it('asks to sign in again, says why, and goes back to the same place', async () => {
    let bellCalls = 0
    const calls = mockApi([], {
      // The header bell is the first request after the session ends.
      'GET /api/v1/notifications/unread-count/': () =>
        ++bellCalls === 1 ? SIGNED_OUT : { body: { unread_count: 0 } },
      'POST /api/v1/auth/login/': { body: { user: user([]) } },
    })
    renderAt('/admin/not-a-real-page#somewhere')

    expect(await screen.findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent(
      'You’ve been signed out. Sign in again to carry on where you left off.',
    )

    signIn()
    expect(
      await screen.findByRole('heading', { name: 'We can’t find that page' }),
    ).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/auth/login/')).toBe(true)
  })

  it('does not treat an ordinary refusal as being signed out', async () => {
    mockApi([], {
      'GET /api/v1/notifications/unread-count/': {
        status: 403,
        body: { detail: 'You do not have permission to perform this action.' },
      },
    })
    renderAt('/admin/not-a-real-page')
    expect(
      await screen.findByRole('heading', { name: 'We can’t find that page' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Sign in' })).not.toBeInTheDocument()
  })
})

describe('Signing in', () => {
  function signedOutApi(loginReply: { status: number; body: unknown }) {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const reply = url.includes('/auth/login/')
          ? loginReply
          : { status: 200, body: { authenticated: false, user: null } }
        return {
          ok: reply.status < 300,
          status: reply.status,
          statusText: '',
          json: async () => reply.body,
        }
      }),
    )
    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    )
  }

  it('explains a lockout in plain words', async () => {
    signedOutApi({
      status: 429,
      body: {
        detail:
          'Too many failed sign-in attempts. Try again in 15 minutes, or ask an admin to unlock your account.',
        locked_out: true,
      },
    })
    await screen.findByRole('button', { name: 'Sign in' })
    signIn()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Too many failed sign-in attempts. Try again in 15 minutes',
    )
  })

  it('shows no signed-out note on an ordinary visit to the sign-in page', async () => {
    signedOutApi({ status: 400, body: { detail: 'Invalid credentials.' } })
    await screen.findByRole('button', { name: 'Sign in' })
    expect(screen.queryByText(/You’ve been signed out/)).not.toBeInTheDocument()
  })
})
