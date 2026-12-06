import { useCallback, useEffect, useRef } from 'react'

import type { AttemptSession, AwayTrip } from '../../../lib/api'

/** Each time the learner leaves a quiz with copy and paste turned off. One state machine, so a
 * switch that fires both `blur` and `visibilitychange` is one trip:
 *
 *   present --leave--> away      (note when, the question on screen, whether the page is hidden)
 *   away    --leave--> away      (only marks the trip as hidden if the page now is)
 *   away    --return-> present   (the trip is finished: "tab" if the page was hidden at any
 *                                 point, "window" if it stayed visible but lost focus)
 *
 * A `return` while present changes nothing. The server drops trips under 2 seconds. */
export interface AwayState {
  status: 'present' | 'away'
  trips: AwayTrip[]
  open: { since: number; hidden: boolean; question: number } | null
}

export type AwayEvent =
  | { type: 'leave'; at: number; hidden: boolean; question: number }
  | { type: 'return'; at: number }
  | { type: 'reset' }

export const initialAway: AwayState = { status: 'present', trips: [], open: null }

/** Plenty for one attempt; the server caps it too. */
const MAX_TRIPS = 500

export function awayReducer(state: AwayState, event: AwayEvent): AwayState {
  switch (event.type) {
    case 'reset':
      return initialAway
    case 'leave':
      if (state.status === 'away' && state.open) {
        if (!event.hidden || state.open.hidden) return state
        return { ...state, open: { ...state.open, hidden: true } }
      }
      return {
        status: 'away',
        trips: state.trips,
        open: { since: event.at, hidden: event.hidden, question: event.question },
      }
    case 'return': {
      if (state.status === 'present' || !state.open) return state
      const trip: AwayTrip = {
        kind: state.open.hidden ? 'tab' : 'window',
        ms: Math.max(0, Math.round(event.at - state.open.since)),
        question: state.open.question,
      }
      return { status: 'present', trips: [...state.trips, trip].slice(0, MAX_TRIPS), open: null }
    }
  }
}

/** What to send with the attempt: a trip still open is finished at `now`. */
export function sessionOf(state: AwayState, now: number): AttemptSession {
  return { trips: awayReducer(state, { type: 'return', at: now }).trips }
}

const isBack = () => document.visibilityState === 'visible' && document.hasFocus()

/** Listens only while `active` (the questions are on screen for a real attempt). `question` gives
 * the 1-based number of the question on screen; `onChange` hears every change (to keep it with the
 * saved draft). Renders nothing and keeps its record in a ref: the learner never sees it. */
export function useAwayCounter(
  active: boolean,
  question: () => number,
  onChange?: (state: AwayState) => void,
) {
  const state = useRef<AwayState>(initialAway)
  const current = useRef(question)
  const changed = useRef(onChange)
  useEffect(() => {
    current.current = question
    changed.current = onChange
  })
  const dispatch = useCallback((event: AwayEvent) => {
    const next = awayReducer(state.current, event)
    if (next === state.current) return
    state.current = next
    changed.current?.(next)
  }, [])

  useEffect(() => {
    if (!active) return
    const leave = () =>
      dispatch({
        type: 'leave',
        at: Date.now(),
        hidden: document.visibilityState === 'hidden',
        question: current.current(),
      })
    const back = () => {
      if (isBack()) dispatch({ type: 'return', at: Date.now() })
    }
    const visibility = () => (document.visibilityState === 'hidden' ? leave() : back())
    window.addEventListener('blur', leave)
    window.addEventListener('focus', back)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      window.removeEventListener('blur', leave)
      window.removeEventListener('focus', back)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [active, dispatch])

  const reset = useCallback(() => dispatch({ type: 'reset' }), [dispatch])
  /** Carry on from a saved record (after a reload). A trip left open by the reload ends now if the
   * page is back in view and focused; it counts as a tab switch, since the page was hidden. */
  const restore = useCallback(
    (saved: AwayState) => {
      state.current = saved
      if (saved.status === 'away' && isBack()) dispatch({ type: 'return', at: Date.now() })
    },
    [dispatch],
  )
  const snapshot = useCallback(() => state.current, [])
  const read = useCallback(() => sessionOf(state.current, Date.now()), [])
  return { reset, restore, snapshot, read }
}
