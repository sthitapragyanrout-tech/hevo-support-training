import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'

import { authApi, onSignedOut, type User } from './api'

interface AuthContextValue {
  user: User | null
  loading: boolean
  /** The session ended while the app was open (not a deliberate sign-out). */
  signedOut: boolean
  /** The sign-in check on load keeps failing (no network, or the server is restarting): we
   * don't know yet whether they are signed in, so the app waits and keeps trying. */
  unreachable: boolean
  /** Check again now instead of waiting for the next try. */
  retryNow: () => void
  login: (login: string, password: string) => Promise<void>
  logout: () => Promise<void>
  /** Change the signed-in person's own password; updates who they are. */
  changePassword: (current: string, next: string) => Promise<void>
}

/** How long to wait before each new try of the sign-in check, in ms (the last repeats). */
const RETRY_MS = [1000, 2000, 4000, 8000, 15000]

const AuthContext = createContext<AuthContextValue | undefined>(undefined)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [signedOut, setSignedOut] = useState(false)
  const [unreachable, setUnreachable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const retryNow = () => setAttempt((n) => n + 1)

  // A request found the session over: drop the user so the app asks them to sign in again
  // (and brings them back to where they were), instead of saves failing quietly.
  useEffect(
    () =>
      onSignedOut(() => {
        setUser(null)
        setSignedOut(true)
      }),
    [],
  )

  // "Am I signed in?" on load. Only the server's answer decides: a failed request (Wi-Fi blip,
  // slow network, the server restarting) is not "signed out", so it is tried again, and the
  // sign-in page is never shown to someone who is still signed in.
  useEffect(() => {
    let cancelled = false
    let timer: number | undefined
    let tries = 0
    function check() {
      window.clearTimeout(timer)
      authApi
        .session()
        .then((res) => {
          if (cancelled) return
          setUser(res.user)
          setUnreachable(false)
          setLoading(false)
        })
        .catch(() => {
          if (cancelled) return
          tries += 1
          // One quick retry before saying anything, so a single blip shows no message.
          if (tries >= 2) setUnreachable(true)
          timer = window.setTimeout(check, RETRY_MS[Math.min(tries, RETRY_MS.length) - 1])
        })
    }
    check()
    window.addEventListener('online', check)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
      window.removeEventListener('online', check)
    }
  }, [attempt])

  async function login(loginValue: string, password: string) {
    const res = await authApi.login(loginValue, password)
    setSignedOut(false)
    setUser(res.user)
  }

  async function logout() {
    await authApi.logout()
    setSignedOut(false)
    setUser(null)
  }

  async function changePassword(current: string, next: string) {
    const res = await authApi.changePassword(current, next)
    setUser(res.user)
  }

  return (
    <AuthContext.Provider value={{
        user,
        loading,
        signedOut,
        unreachable,
        retryNow,
        login,
        logout,
        changePassword,
      }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within an AuthProvider')
  return ctx
}
