import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { AttemptResult } from '../../lib/api'
import { QuizResults } from './activities/QuizResults'
import { choiceVerdict, type Question } from './activities/quizTypes'

const question = (text: string, multiple: boolean): Question => ({
  text,
  choices: ['A', 'B', 'C', 'D'],
  multiple,
  written: false,
  maxMarks: 1,
})

const QUESTIONS = [
  question('One right', false),
  question('Two right', true),
  question('Three right', true),
]

function result(over: Partial<AttemptResult> = {}): AttemptResult {
  return {
    state: 'started',
    passed: false,
    score: 3 / 6,
    correct: 3,
    total: 6,
    needed: 5,
    attempts_left: 2,
    picks: [[1], [0], [0, 1, 2]],
    review: [
      { correct: true },
      { correct: false, marks: 1, max: 2 },
      { correct: false, marks: 0, max: 3 },
    ],
    history: [],
    ...over,
  }
}

describe('Part marks for multiple-answer questions', () => {
  it('words each verdict with its marks', () => {
    expect(choiceVerdict({ correct: true })).toBe('Correct')
    expect(choiceVerdict({ correct: false })).toBe('Not quite')
    expect(choiceVerdict({ correct: true, marks: 3, max: 3 })).toBe('Correct · 3 of 3 marks')
    expect(choiceVerdict({ correct: false, marks: 1, max: 2 })).toBe('Partly right · 1 of 2 marks')
    expect(choiceVerdict({ correct: false, marks: 0, max: 3 })).toBe('Not quite · 0 of 3 marks')
  })

  it('counts the result in points and shows each question’s marks in the review', () => {
    render(
      <QuizResults
        result={result()}
        questions={QUESTIONS}
        passMark={0.7}
        canTryAgain
        bestScore={0.5}
        onTryAgain={() => {}}
        partMarks
      />,
    )
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('3 of 6 points.')
    expect(status).toHaveTextContent('You need 5 of 6 to pass.')

    fireEvent.click(screen.getByRole('button', { name: 'Review answers' }))
    expect(screen.getByText('Correct')).toBeInTheDocument()
    expect(screen.getByText('Partly right · 1 of 2 marks')).toBeInTheDocument()
    expect(screen.getByText('Not quite · 0 of 3 marks')).toBeInTheDocument()
    // Several picks show as ticked checkboxes on a multiple-answer question.
    const boxes = screen.getAllByRole('checkbox')
    expect(boxes.filter((b) => (b as HTMLInputElement).checked)).toHaveLength(1 + 3)
  })

  it('still says "correct" for a quiz without part marks', () => {
    render(
      <QuizResults
        result={result({ correct: 1, total: 3, needed: 2, review: [{ correct: true }, { correct: false }, { correct: false }] })}
        questions={QUESTIONS}
        passMark={0.7}
        canTryAgain
        bestScore={0.33}
        onTryAgain={() => {}}
      />,
    )
    expect(screen.getByRole('status')).toHaveTextContent('1 of 3 correct.')
  })
})
