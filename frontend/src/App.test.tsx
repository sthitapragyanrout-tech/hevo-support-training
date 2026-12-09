import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from './App'
import { mockApi, renderAt } from './features/admin/testHelpers'
import { AuthProvider } from './lib/auth'

afterEach(() => vi.unstubAllGlobals())

describe('App', () => {
  it('redirects an unauthenticated visitor to the login page', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: async () => ({ authenticated: false, user: null }),
      })),
    )
    render(
      <MemoryRouter initialEntries={['/']}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </MemoryRouter>,
    )
    // The server answers "not signed in": ProtectedRoute sends them to /login.
    expect(await screen.findByRole('button', { name: /sign in/i })).toBeInTheDocument()
  })

  it('says so, inside the app, when the address does not exist, and offers the way back', async () => {
    mockApi([], {})
    renderAt('/admin/not-a-real-page')
    expect(
      await screen.findByRole('heading', { name: 'We can’t find that page' }),
    ).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Back to My courses' })).toHaveAttribute('href', '/')
    // Still inside the shell: the header and navigation are there.
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeInTheDocument()
  })
})
