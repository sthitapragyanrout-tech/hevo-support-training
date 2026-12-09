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

describe('When the sign-in check on load fails', () => {
  /** The session check fails `failures` times (no network), then answers with a signed-in user;
   * any other request gets an empty answer. */
  function flakySession(failures: number) {
    let calls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.includes('/auth/session/')) {
          calls += 1
          if (calls <= failures) throw new TypeError('Failed to fetch')
          return {
            ok: true,
            status: 200,
            statusText: 'OK',
            json: async () => ({ authenticated: true, user: user([]) }),
          }
        }
        return { ok: true, status: 200, statusText: 'OK', json: async () => ({}) }
      }),
    )
    return () => calls
  }

  it('tries again and never shows the sign-in page to someone still signed in', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const calls = flakySession(2)
      renderAt('/admin/not-a-real-page')
      await vi.advanceTimersByTimeAsync(1000)
      expect(screen.queryByRole('button', { name: 'Sign in' })).not.toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(2000)
      expect(
        await screen.findByRole('heading', { name: 'We can’t find that page' }),
      ).toBeInTheDocument()
      expect(calls()).toBe(3)
      expect(screen.queryByRole('button', { name: 'Sign in' })).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('says it can’t reach the server while it keeps failing, and offers to try now', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const calls = flakySession(3)
      renderAt('/admin/not-a-real-page')
      await vi.advanceTimersByTimeAsync(1000)
      expect(
        await screen.findByRole('heading', { name: 'Can’t reach the server' }),
      ).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Sign in' })).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
      await vi.advanceTimersByTimeAsync(0)
      expect(calls()).toBe(3)
      fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
      expect(
        await screen.findByRole('heading', { name: 'We can’t find that page' }),
      ).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })
})
