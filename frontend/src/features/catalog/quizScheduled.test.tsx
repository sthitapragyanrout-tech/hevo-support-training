import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { describeSchedule, formatLeft, openness, parseSchedule } from './activities/quizSchedule'
import { mockLearnerApi } from './testApi'
import { SAMPLE_QUESTIONS } from './testData'

afterEach(() => vi.unstubAllGlobals())

const HOUR = 3600 * 1000
const RUN = '/api/v1/progress/activities/2/run/'
const START = '/api/v1/progress/activities/2/start/'
const ATTEMPTS = '/api/v1/progress/activities/2/attempts/'
const STATE = '/api/v1/progress/activities/2/run/state/'

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

interface Server {
  run: { started_at: string; deadline: string | null; answers: unknown[] } | null
  saves: unknown[]
  submits: unknown[]
  /** An admin paused the open attempt. */
  paused: boolean
  /** How the last attempt ended, once there is none open (the state check says so). */
  lastEnd: string | null
  /** The state check can't be reached. */
  stateFails: boolean
  stateChecks: number
}

/** The sample quiz as a scheduled quiz: the course page carries no questions; the server hands
 * them out on start, keeps the run, takes autosaves, and can say time is up (409). */
function scheduledApi({
  opens = Date.now() - HOUR,
  closes = Date.now() + 2 * HOUR,
  limit = 60,
  inProgress = false,
  deadlineIn = 60 * 60 * 1000,
  saveFails = false,
  reviewStage = false,
  exam = false,
  tried = null,
  paused = false,
  notDueBy = null,
  withdrawn = false,
}: {
  opens?: number | null
  closes?: number | null
  limit?: number | null
  inProgress?: boolean
  deadlineIn?: number
  saveFails?: boolean
  reviewStage?: boolean
  exam?: boolean
  /** Already tried once: the (masked) state, tries left and any unlock. */
  tried?: { state: string; attemptsLeft: number; unlockedUntil?: number } | null
  /** The open attempt starts paused by an admin. */
  paused?: boolean
  /** An admin gave this much more time: an automatic submit is refused as not due. */
  notDueBy?: number | null
  /** The last attempt was withdrawn by an admin. */
  withdrawn?: boolean
} = {}) {
  const schedule = {
    opens_at: opens === null ? null : new Date(opens).toISOString(),
    closes_at: closes === null ? null : new Date(closes).toISOString(),
    time_limit_minutes: limit,
  }
  const { calls } = mockLearnerApi({
    quizConfig: {
      questions: [],
      scheduled: true,
      schedule,
      question_count: 2,
      points: 2,
      ...(exam ? { no_copy_paste: true } : {}),
    },
  })
  const base = globalThis.fetch as unknown as (url: string, init?: RequestInit) => Promise<Response>
  const server: Server = {
    run: inProgress
      ? {
          started_at: new Date().toISOString(),
          deadline: new Date(Date.now() + deadlineIn).toISOString(),
          answers: [[1], []],
        }
      : null,
    saves: [],
    submits: [],
    paused,
    lastEnd: null,
    stateFails: false,
    stateChecks: 0,
  }
  const reply = (status: number, body: unknown) =>
    ({ ok: status < 300, status, statusText: 'x', json: async () => body }) as Response
  const runPayload = () => ({
    ...server.run,
    server_now: new Date().toISOString(),
    questions: SAMPLE_QUESTIONS,
    paused_at: server.paused ? new Date().toISOString() : null,
  })
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = (init.method ?? 'GET').toUpperCase()
      const path = url.split('?')[0]
      const body = typeof init.body === 'string' ? JSON.parse(init.body) : undefined
      calls.push({ method, path, ...(body ? { body } : {}) })
      if (path === STATE && method === 'GET') {
        server.stateChecks += 1
        if (server.stateFails) return reply(500, { detail: 'Down.' })
        const now = new Date().toISOString()
        if (!server.run) {
          const lastEnd = server.lastEnd ? { how: server.lastEnd, at: now } : null
          return reply(200, { state: 'none', deadline: null, paused_at: null, server_now: now, last_end: lastEnd })
        }
        return reply(200, {
          state: server.paused ? 'paused' : 'running',
          deadline: server.run.deadline,
          paused_at: server.paused ? now : null,
          server_now: now,
          last_end: null,
        })
      }
      if (path === START && method === 'POST' && body?.attempt) {
        server.run ??= {
          started_at: new Date().toISOString(),
          deadline: limit ? new Date(Date.now() + deadlineIn).toISOString() : null,
          answers: [[], []],
        }
        return reply(200, { state: 'started', run: runPayload() })
      }
      if (path === RUN && method === 'GET') {
        return server.run ? reply(200, runPayload()) : reply(404, { detail: 'None.' })
      }
      if (path === RUN && method === 'PUT') {
        if (server.paused) return reply(423, { detail: 'Paused.', paused: true })
        if (!server.run) return reply(404, { detail: 'There’s no attempt in progress.' })
        if (saveFails) return reply(409, { detail: 'Your time ran out.', ended: true })
        server.saves.push(body)
        return reply(200, { saved_at: new Date().toISOString(), deadline: server.run?.deadline })
      }
      if (path === ATTEMPTS && method === 'POST') {
        if (server.paused) return reply(423, { detail: 'Paused.', paused: true })
        if (body?.auto && notDueBy && server.run) {
          server.run.deadline = new Date(Date.now() + notDueBy).toISOString()
          server.submits.push({ refused: body })
          return reply(409, {
            detail: 'You have more time.',
            not_due: true,
            deadline: server.run.deadline,
            server_now: new Date().toISOString(),
          })
        }
        server.submits.push(body)
        server.run = null
        // Held: the learner is told only that it was submitted.
        return reply(201, { state: 'submitted', held: true, stage: 'submitted', attempts_left: 0 })
      }
      if (path === ATTEMPTS && method === 'GET' && reviewStage) {
        return reply(200, {
          history: [],
          latest: {
            state: 'submitted',
            held: true,
            stage: 'review',
            attempts_left: null,
            picks: [[1], []],
            questions: SAMPLE_QUESTIONS,
          },
        })
      }
      const response = await base(url, init)
      if (path === '/api/v1/progress/courses/1/' && server.run) {
        const data = await response.json()
        return reply(200, {
          ...data,
          quiz_runs: {
            2: {
              in_progress: true,
              deadline: server.run.deadline,
              unlocked_until: null,
              paused: server.paused,
            },
          },
        })
      }
      if (path === '/api/v1/progress/courses/1/' && withdrawn && !server.run) {
        const data = await response.json()
        return reply(200, {
          ...data,
          quiz_runs: {
            2: { in_progress: false, deadline: null, unlocked_until: null, withdrawn: true },
          },
        })
      }
      if (
        path === '/api/v1/progress/courses/1/' &&
        (server.submits.length || reviewStage || tried)
      ) {
        const data = await response.json()
        return reply(200, {
          ...data,
          activities: { ...data.activities, 2: tried?.state ?? 'submitted' },
          attempts: {
            2: {
              count: 1,
              best_score: null,
              last_score: null,
              attempts_left: tried?.attemptsLeft ?? 0,
              held: true,
              stage: reviewStage ? 'review' : 'submitted',
            },
          },
          ...(tried?.unlockedUntil
            ? {
                quiz_runs: {
                  2: {
                    in_progress: false,
                    deadline: null,
                    unlocked_until: new Date(tried.unlockedUntil).toISOString(),
                  },
                },
              }
            : {}),
        })
      }
      return response
    }),
  )
  return { calls, server }
}

const row = () => screen.getByText('Sources quiz').closest('li')!

describe('Schedule helpers', () => {
  it('say where a learner stands', () => {
    const plan = { opensAt: 1000, closesAt: 2000, limitMinutes: 60 }
    expect(openness(plan, 500, null)).toBe('locked')
    expect(openness(plan, 1500, null)).toBe('open')
    expect(openness(plan, 2500, null)).toBe('closed')
    expect(openness(plan, 2500, 3000)).toBe('open') // unlocked for them
    expect(formatLeft(65_000)).toBe('1:05')
    expect(formatLeft(3_725_000)).toBe('1:02:05')
    expect(formatLeft(-5)).toBe('0:00')
    expect(describeSchedule({ opensAt: null, closesAt: null, limitMinutes: 45 })).toBe('45 min')
    expect(parseSchedule({ questions: [] })).toBeNull()
  })
})

describe('A scheduled quiz', () => {
  it('before it opens says when, offers no Start and has no questions on the page', async () => {
    scheduledApi({ opens: Date.now() + HOUR })
    renderAt('/courses/1/lessons/3')
    await screen.findByText('Sources quiz')
    await waitFor(() => expect(within(row()).getByText(/^Opens /)).toBeInTheDocument())
    expect(within(row()).queryByRole('button', { name: /Start quiz/ })).not.toBeInTheDocument()
    expect(screen.queryByText(SAMPLE_QUESTIONS[0].text)).not.toBeInTheDocument()
  })

  it('after it closes says so', async () => {
    scheduledApi({ opens: Date.now() - 2 * HOUR, closes: Date.now() - HOUR })
    renderAt('/courses/1/lessons/3')
    await screen.findByText('Sources quiz')
    await waitFor(() => expect(within(row()).getByText('Closed')).toBeInTheDocument())
  })

  it('starts on the server, shows the time left, allows skipping and autosaves', async () => {
    const { calls, server } = scheduledApi()
    renderAt('/courses/1/lessons/3')
    const start = await screen.findByRole('button', { name: 'Start quiz' })
    await waitFor(() => expect(start).toBeEnabled())
    fireEvent.click(start)
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    expect(calls).toContainEqual({ method: 'POST', path: START, body: { attempt: true } })
    expect(screen.getByText(/Time left/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled() // may skip
    fireEvent.click(screen.getByLabelText('A source'))
    await waitFor(() => expect(server.saves).toContainEqual({ answers: [[0], []] }), {
      timeout: 4000,
    })
  })

  it('goes straight back into the attempt in progress after a reload', async () => {
    const { calls } = scheduledApi({ inProgress: true })
    renderAt('/courses/1/lessons/3')
    // No click: the attempt reopens by itself, with the server's saved answer.
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    expect(screen.getByLabelText('A destination')).toBeChecked()
    expect(calls.filter((c) => c.path === RUN && c.method === 'GET')).toHaveLength(1)
  })

  it('in exam mode, tells the server each reopening is a new page', async () => {
    const { server } = scheduledApi({ inProgress: true, exam: true })
    const first = renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    fireEvent.click(screen.getByLabelText('A source'))
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(0), { timeout: 4000 })
    first.unmount() // the page reloads
    const pageOf = (save: unknown) => (save as { session?: { page?: string } }).session?.page
    const firstPage = pageOf(server.saves.at(-1))
    expect(firstPage).toMatch(/\w+-\w+/)

    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    fireEvent.click(screen.getByLabelText('A destination'))
    await waitFor(() => expect(pageOf(server.saves.at(-1))).not.toBe(firstPage), {
      timeout: 4000,
    })
    expect(pageOf(server.saves.at(-1))).toMatch(/\w+-\w+/)
  })

  it('stays closed once the learner closes it, and Continue opens it again', async () => {
    scheduledApi({ inProgress: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    const resume = await screen.findByRole('button', { name: 'Continue quiz' })
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByText(SAMPLE_QUESTIONS[0].text)).not.toBeInTheDocument()
    fireEvent.click(resume)
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
  })

  it('sends at most one save every two seconds, however many changes', async () => {
    const { server } = scheduledApi({ inProgress: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    await new Promise((r) => setTimeout(r, 2100)) // past the gap left by the reopen
    const before = server.saves.length
    for (let i = 0; i < 10; i++) {
      fireEvent.click(screen.getByLabelText(i % 2 ? 'A destination' : 'A source'))
      fireEvent.click(screen.getByRole('button', { name: 'Next' }))
      fireEvent.click(await screen.findByRole('button', { name: 'Back' }))
    }
    await waitFor(() => expect(server.saves.length).toBeGreaterThan(before), { timeout: 3000 })
    await new Promise((r) => setTimeout(r, 2500))
    expect(server.saves.length - before).toBeLessThanOrEqual(2)
    expect(server.saves.at(-1)).toEqual({ answers: [[1], []] }) // the latest answers
  }, 10000)

  it('submits by itself when the time runs out', async () => {
    const { server } = scheduledApi({ inProgress: true, deadlineIn: 1500 })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    await waitFor(() => expect(server.submits).toHaveLength(1), { timeout: 5000 })
    // Sent as the countdown's own submit, after checking the time really is up.
    expect(server.submits[0]).toEqual({ answers: [[1], []], auto: true })
    expect(server.stateChecks).toBeGreaterThan(0)
  })

  it('doesn’t submit at zero when an admin has given more time: it carries on', async () => {
    const { server } = scheduledApi({ inProgress: true, deadlineIn: 1500 })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    // More time given on the server after this screen loaded its deadline.
    server.run!.deadline = new Date(Date.now() + 20 * 60 * 1000).toISOString()
    await waitFor(() => expect(server.stateChecks).toBeGreaterThan(0), { timeout: 4000 })
    await new Promise((r) => setTimeout(r, 500))
    expect(server.submits).toHaveLength(0)
    expect(screen.getByText(SAMPLE_QUESTIONS[0].text)).toBeInTheDocument()
    expect(screen.getByText(/^Time left/)).toHaveTextContent(/Time left (19|20):\d\d/)
  })

  it('if the check can’t be made, the server’s refusal of an early submit keeps it going', async () => {
    const { server } = scheduledApi({ inProgress: true, deadlineIn: 1200, notDueBy: 15 * 60 * 1000 })
    server.stateFails = true
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    await waitFor(() => expect(server.submits).toHaveLength(1), { timeout: 4000 })
    expect(server.submits[0]).toEqual({ refused: { answers: [[1], []], auto: true } })
    await new Promise((r) => setTimeout(r, 300))
    expect(screen.getByText(SAMPLE_QUESTIONS[0].text)).toBeInTheDocument()
    expect(screen.getByText(/^Time left/)).toHaveTextContent(/Time left 1[45]:\d\d/)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('a paused attempt shows no questions, and carries on when resumed', async () => {
    const { server } = scheduledApi({ inProgress: true, paused: true })
    renderAt('/courses/1/lessons/3')
    expect(await screen.findByText('Paused by an administrator.')).toBeInTheDocument()
    expect(screen.queryByText(SAMPLE_QUESTIONS[0].text)).not.toBeInTheDocument()
    expect(screen.queryByText(/^Time left/)).not.toBeInTheDocument()
    server.paused = false
    expect(
      await screen.findByText(SAMPLE_QUESTIONS[0].text, undefined, { timeout: 7000 }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Paused by an administrator.')).not.toBeInTheDocument()
  }, 10000)

  it('pauses as soon as a save is refused because an admin paused it', async () => {
    const { server } = scheduledApi({ inProgress: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    server.paused = true
    fireEvent.click(screen.getByLabelText('A source'))
    expect(
      await screen.findByText('Paused by an administrator.', undefined, { timeout: 4000 }),
    ).toBeInTheDocument()
    expect(screen.queryByText(SAMPLE_QUESTIONS[0].text)).not.toBeInTheDocument()
  })

  it('says so when an admin ends the attempt while it is open', async () => {
    const { server } = scheduledApi({ inProgress: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    server.run = null
    server.lastEnd = 'ended'
    expect(
      await screen.findByText(
        'An administrator ended your attempt and submitted the answers you had saved.',
        undefined,
        { timeout: 7000 },
      ),
    ).toBeInTheDocument()
    expect(screen.queryByText(SAMPLE_QUESTIONS[0].text)).not.toBeInTheDocument()
  }, 10000)

  it('says so when an admin withdraws it, there and on a later visit', async () => {
    const { server } = scheduledApi({ inProgress: true, withdrawn: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    server.run = null
    server.lastEnd = 'withdrawn'
    expect(
      await screen.findByText(
        'An administrator withdrew your attempt. It doesn’t count as a try.',
        undefined,
        { timeout: 7000 },
      ),
    ).toBeInTheDocument()
    expect(
      await screen.findByText('Your last attempt was withdrawn and didn’t count'),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start quiz' })).toBeInTheDocument()
  }, 10000)

  it('says so when the server reports the time already ran out', async () => {
    scheduledApi({ inProgress: true, saveFails: true })
    renderAt('/courses/1/lessons/3')
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    fireEvent.click(screen.getByLabelText('A source'))
    expect(
      await screen.findByText('Your time ran out, so your answers were submitted.', undefined, {
        timeout: 4000,
      }),
    ).toBeInTheDocument()
  })
})

describe('Held results', () => {
  it('after submitting, the learner is told only that it was submitted', async () => {
    scheduledApi()
    renderAt('/courses/1/lessons/3')
    const start = await screen.findByRole('button', { name: 'Start quiz' })
    await waitFor(() => expect(start).toBeEnabled())
    fireEvent.click(start)
    await screen.findByText(SAMPLE_QUESTIONS[0].text)
    fireEvent.click(screen.getByLabelText('A source'))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Submit answers' }))
    const note = await screen.findByText('Your results will be available after evaluation.')
    expect(note.closest('[role="status"]')).toHaveTextContent('Submitted')
    expect(screen.queryByText(/%/)).not.toBeInTheDocument()
    await waitFor(() =>
      expect(row()).toHaveTextContent('Quiz · Submitted · results after evaluation'),
    )
  })

  it('offers no second try once the result is held as "submitted" (passed or out of tries)', async () => {
    scheduledApi({ tried: { state: 'submitted', attemptsLeft: 1 } })
    renderAt('/courses/1/lessons/3')
    await screen.findByRole('button', { name: 'View results' })
    expect(within(row()).queryByRole('button', { name: /Try again|Start quiz/ })).toBeNull()
  })

  it('offers Try again in the window to someone who failed with a try left', async () => {
    scheduledApi({ tried: { state: 'started', attemptsLeft: 1 } })
    renderAt('/courses/1/lessons/3')
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('offers Try again after the window when an admin unlocked a retake', async () => {
    scheduledApi({
      opens: Date.now() - 3 * HOUR,
      closes: Date.now() - HOUR,
      tried: { state: 'submitted', attemptsLeft: 0, unlockedUntil: Date.now() + HOUR },
    })
    renderAt('/courses/1/lessons/3')
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('after the quiz closes, shows their own answers and nothing about marks', async () => {
    scheduledApi({ opens: Date.now() - 2 * HOUR, closes: Date.now() - HOUR, reviewStage: true })
    renderAt('/courses/1/lessons/3')
    fireEvent.click(await screen.findByRole('button', { name: 'View results' }))
    const answers = await screen.findByRole('list', { name: 'Your answers' })
    expect(answers).toHaveTextContent(SAMPLE_QUESTIONS[0].text)
    expect(within(answers).getByText('(your answer)', { exact: false })).toBeInTheDocument()
    expect(screen.getByText(/once the results are published/)).toBeInTheDocument()
    for (const word of ['Correct', 'Not correct', 'Passed', 'Not passed']) {
      expect(screen.queryByText(word)).not.toBeInTheDocument()
    }
    expect(screen.queryByText(/%/)).not.toBeInTheDocument()
  })
})

describe('A quiz an admin hid, for a learner who attempted it', () => {
  it('shows as before, with no label and nothing to start', async () => {
    mockLearnerApi({
      quizConfig: { questions: [], locked_by_admin: true, question_count: 2, pass_threshold: 0.7 },
    })
    renderAt('/courses/1/lessons/3')
    await screen.findByText('Sources quiz')
    expect(within(row()).getByText(/2 questions/)).toBeInTheDocument()
    expect(within(row()).queryByRole('button', { name: /Start quiz|Try again/ })).toBeNull()
    expect(document.body.textContent).not.toMatch(/hidden/i)
  })
})
