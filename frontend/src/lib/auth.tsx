import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'

import { authApi, onSignedOut, type User } from './api'

interface AuthContextValue {
  user: User | null
  loading: boolean
  /** The session ended while the app was open (not a deliberate sign-out). */
  signedOut: boolean
  /** Whose session that was: only they are taken back to where they were. */
  endedFor: number | null
  /** They pressed Log out: the next sign-in starts from the home page. */
  signedOutOnPurpose: boolean
  /** The sign-in check on load keeps failing (no network, or the server is restarting): we
   * don't know yet whether they are signed in, so the app waits and keeps trying. */
  unreachable: boolean
  /** Check again now instead of waiting for the next try. */
  retryNow: () => void
  login: (login: string, password: string) => Promise<User>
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
  const [endedFor, setEndedFor] = useState<number | null>(null)
  const [signedOutOnPurpose, setSignedOutOnPurpose] = useState(false)
  // Who is signed in, for the session-ended listener (set up once) to read.
  const current = useRef<User | null>(null)
  useEffect(() => {
    current.current = user
  }, [user])
  const [unreachable, setUnreachable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const retryNow = () => setAttempt((n) => n + 1)

  // A request found the session over: drop the user so the app asks them to sign in again
  // (and brings them back to where they were), instead of saves failing quietly.
  useEffect(
    () =>
      onSignedOut(() => {
        setEndedFor(current.current?.id ?? null)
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
    setSignedOutOnPurpose(false)
    setUser(res.user)
    return res.user
  }

  async function logout() {
    await authApi.logout()
    setSignedOut(false)
    setEndedFor(null)
    setSignedOutOnPurpose(true)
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
        endedFor,
        signedOutOnPurpose,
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
