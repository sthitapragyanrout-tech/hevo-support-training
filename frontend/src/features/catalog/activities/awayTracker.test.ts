import { describe, expect, it } from 'vitest'

import { awayReducer, initialAway, sessionOf, type AwayEvent } from './awayTracker'

const run = (events: AwayEvent[]) => events.reduce(awayReducer, initialAway)
const blur = (at: number, question = 1): AwayEvent => ({
  type: 'leave',
  at,
  hidden: false,
  question,
})
const hide = (at: number, question = 1): AwayEvent => ({
  type: 'leave',
  at,
  hidden: true,
  question,
})
const back = (at: number): AwayEvent => ({ type: 'return', at })

describe('away tracker', () => {
  it('records a tab switch once even though blur and visibilitychange both fire', () => {
    const state = run([blur(1000, 3), hide(1001, 3), back(6000)])
    expect(state.status).toBe('present')
    expect(state.trips).toEqual([{ kind: 'tab', ms: 5000, question: 3 }])
  })

  it('is a tab switch whichever event comes first', () => {
    expect(run([hide(0), blur(1), back(4000)]).trips).toEqual([
      { kind: 'tab', ms: 4000, question: 1 },
    ])
  })

  it('is a click into another window when the page stays visible', () => {
    expect(run([blur(0, 2), back(3000)]).trips).toEqual([{ kind: 'window', ms: 3000, question: 2 }])
  })

  it('becomes a tab switch if the page is hidden later in the same trip', () => {
    expect(run([blur(0), hide(2000), back(5000)]).trips).toEqual([
      { kind: 'tab', ms: 5000, question: 1 },
    ])
  })

  it('keeps the question that was on screen when the learner left', () => {
    const state = run([blur(0, 4), hide(10, 7), back(3000)])
    expect(state.trips[0].question).toBe(4)
  })

  it('keeps separate trips apart', () => {
    const state = run([hide(0, 1), back(2000), blur(10_000, 5), back(13_000)])
    expect(state.trips).toEqual([
      { kind: 'tab', ms: 2000, question: 1 },
      { kind: 'window', ms: 3000, question: 5 },
    ])
  })

  it('ignores a return while present and a second return after the trip ended', () => {
    const state = run([back(500), blur(1000), back(2000), back(9000)])
    expect(state.trips).toEqual([{ kind: 'window', ms: 1000, question: 1 }])
  })

  it('finishes a trip still open when the attempt is sent', () => {
    expect(sessionOf(run([hide(1000, 2)]), 4000)).toEqual({
      trips: [{ kind: 'tab', ms: 3000, question: 2 }],
    })
    expect(sessionOf(initialAway, 4000)).toEqual({ trips: [] })
  })

  it('starts again from nothing on reset', () => {
    expect(run([blur(0), { type: 'reset' }])).toEqual(initialAway)
  })
})
