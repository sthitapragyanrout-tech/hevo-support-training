import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'

import App from '../../App'
import { AuthProvider } from '../../lib/auth'
import { mockLearnerApi, type Call } from './testApi'

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  )
}

let visibility: DocumentVisibilityState = 'visible'
Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => visibility })

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  visibility = 'visible'
})

const click = (label: string | RegExp) =>
  fireEvent.click(within(document.body).getByRole('button', { name: label }))

async function startQuiz() {
  const start = await screen.findByRole('button', { name: 'Start quiz' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
  await screen.findByText(/Question 1 of 2/)
}

async function takeAndSubmit() {
  fireEvent.click(screen.getByLabelText('A source'))
  click('Next')
  await screen.findByText(/Question 2 of 2/)
  fireEvent.click(screen.getByLabelText('Full load'))
  fireEvent.click(screen.getByLabelText('Incremental'))
  click('Submit answers')
  await screen.findByRole('status')
}

const attemptBody = (calls: Call[]) =>
  calls.find((c) => c.method === 'POST' && c.path.endsWith('/activities/2/attempts/'))?.body as
    | {
        answers: unknown
        session?: { trips: { kind: string; ms: number; question: number }[] }
      }
    | undefined

/** Switch to another tab: the window loses focus and the page is hidden. */
function leaveForTab() {
  visibility = 'hidden'
  act(() => {
    window.dispatchEvent(new Event('blur'))
    document.dispatchEvent(new Event('visibilitychange'))
  })
}

function comeBack() {
  visibility = 'visible'
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event('focus'))
  })
}

describe('A quiz with copy and paste turned off', () => {
  it('tells the learner and blocks copying the questions and pasting', async () => {
    mockLearnerApi({ quizNoCopyPaste: true })
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    expect(screen.getByText('Copy and paste are turned off for this quiz.')).toBeInTheDocument()
    const prompt = screen.getByText('Where does a pipeline read its data from?')
    // fireEvent returns false when the handler prevented the default action.
    expect(fireEvent.copy(prompt)).toBe(false)
    expect(fireEvent.cut(prompt)).toBe(false)
    expect(fireEvent.paste(prompt)).toBe(false)
    expect(fireEvent.drop(prompt)).toBe(false)
  })

  it('notes the attempt at Start and sends how often the learner left, saying nothing', async () => {
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    const { calls } = mockLearnerApi({ quizNoCopyPaste: true })
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    await waitFor(() =>
      expect(calls).toContainEqual({
        method: 'POST',
        path: '/api/v1/progress/activities/2/start/',
        body: { attempt: true },
      }),
    )

    leaveForTab() // blur + hidden on question 1: one tab switch
    comeBack()
    fireEvent.click(screen.getByLabelText('A source'))
    click('Next')
    await screen.findByText(/Question 2 of 2/)
    act(() => window.dispatchEvent(new Event('blur'))) // another app on question 2, page visible
    act(() => window.dispatchEvent(new Event('focus')))
    expect(document.body.textContent).not.toMatch(/left the quiz|switch|tab/i)

    fireEvent.click(screen.getByLabelText('Full load'))
    fireEvent.click(screen.getByLabelText('Incremental'))
    click('Submit answers')
    await screen.findByRole('status')
    const trips = attemptBody(calls)?.session?.trips ?? []
    expect(trips.map((t) => [t.kind, t.question])).toEqual([
      ['tab', 1],
      ['window', 2],
    ])
    expect(trips.every((t) => t.ms >= 0)).toBe(true)
    expect(document.body.textContent).not.toMatch(/left the quiz|switch/i)
  })

  it('does not count a return until the page is visible and focused', async () => {
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    const { calls } = mockLearnerApi({ quizNoCopyPaste: true })
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    leaveForTab()
    visibility = 'visible'
    act(() => document.dispatchEvent(new Event('visibilitychange'))) // visible, not focused yet
    leaveForTab() // still the same trip
    focus.mockReturnValue(true)
    comeBack()
    await takeAndSubmit()
    expect(attemptBody(calls)?.session?.trips).toHaveLength(1)
  })
})

describe('An ordinary quiz', () => {
  it('says nothing about copy and paste, allows it, and sends no report', async () => {
    const { calls } = mockLearnerApi()
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    expect(screen.queryByText(/Copy and paste/)).not.toBeInTheDocument()
    expect(fireEvent.paste(screen.getByText('Where does a pipeline read its data from?'))).toBe(
      true,
    )
    leaveForTab()
    comeBack()
    await takeAndSubmit()
    expect(attemptBody(calls)).toEqual({ answers: [[0], [0, 1]] })
    expect(calls.some((c) => c.path.endsWith('/activities/2/start/'))).toBe(false)
  })
})

describe('Unsent answers', () => {
  it('survive a reload: the quiz offers to continue where the learner left off', async () => {
    mockLearnerApi()
    const first = renderAt('/courses/1/lessons/3')
    await startQuiz()
    fireEvent.click(screen.getByLabelText('A source'))
    click('Next')
    await screen.findByText(/Question 2 of 2/)
    fireEvent.click(screen.getByLabelText('Full load'))
    first.unmount() // the page reloads

    renderAt('/courses/1/lessons/3')
    const resume = await screen.findByRole('button', { name: 'Continue quiz' })
    await waitFor(() => expect(resume).toBeEnabled())
    fireEvent.click(resume)
    await screen.findByText(/Question 2 of 2/)
    expect(screen.getByLabelText('Full load')).toBeChecked()
    click('Back')
    await screen.findByText(/Question 1 of 2/)
    expect(screen.getByLabelText('A source')).toBeChecked()
  })

  it('are forgotten once submitted', async () => {
    mockLearnerApi()
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    await takeAndSubmit()
    expect(window.localStorage.length).toBe(0)
    expect(screen.queryByRole('button', { name: 'Continue quiz' })).not.toBeInTheDocument()
  })

  it('keep the exam-mode record too, so a reload counts as leaving rather than wiping it', async () => {
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    const { calls } = mockLearnerApi({ quizNoCopyPaste: true })
    const first = renderAt('/courses/1/lessons/3')
    await startQuiz()
    leaveForTab() // a tab switch before the reload
    comeBack()
    visibility = 'hidden'
    act(() => document.dispatchEvent(new Event('visibilitychange'))) // the reload hides the page
    first.unmount()
    visibility = 'visible'

    renderAt('/courses/1/lessons/3')
    fireEvent.click(await screen.findByRole('button', { name: 'Continue quiz' }))
    await screen.findByText(/Question 1 of 2/)
    await takeAndSubmit()
    const trips = attemptBody(calls)?.session?.trips ?? []
    expect(trips.map((t) => t.kind)).toEqual(['tab', 'tab'])
  })

  it('are not kept in a staff preview', async () => {
    mockLearnerApi()
    renderAt('/courses/1/lessons/3?preview=1')
    await screen.findByText('Sources quiz')
    expect(window.localStorage.length).toBe(0)
  })
})

describe('After submitting', () => {
  it('the results and the reviewed questions still cannot be copied', async () => {
    mockLearnerApi({ quizNoCopyPaste: true })
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    await takeAndSubmit()
    expect(fireEvent.copy(screen.getByRole('status'))).toBe(false)
    const review = screen.queryByRole('button', { name: /review/i })
    if (review) fireEvent.click(review)
    const question = await screen.findByText(/Where does a pipeline read its data from\?/)
    expect(fireEvent.copy(question)).toBe(false)
  })

  it('an ordinary quiz’s results can be copied', async () => {
    mockLearnerApi()
    renderAt('/courses/1/lessons/3')
    await startQuiz()
    await takeAndSubmit()
    expect(fireEvent.copy(screen.getByRole('status'))).toBe(true)
  })
})
