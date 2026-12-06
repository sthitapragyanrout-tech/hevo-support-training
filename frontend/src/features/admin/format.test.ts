import { describe, expect, it } from 'vitest'

import { actionLabel } from './format'

describe('audit action labels', () => {
  it('say what happened in plain words', () => {
    expect(actionLabel('results.reset_attempts')).toBe('Reset attempts')
    expect(actionLabel('quiz.unlock')).toBe('Let a learner start a quiz')
    expect(actionLabel('quiz.extend')).toBe('Gave a learner more quiz time')
    expect(actionLabel('quiz.time_up')).toBe('Quiz submitted when time ran out')
    expect(actionLabel('quiz.publish_results')).toBe('Published quiz results')
  })
})
