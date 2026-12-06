import { afterEach, describe, expect, it, vi } from 'vitest'

import { initialAway } from './awayTracker'
import { clearDraft, draftKey, loadDraft, saveDraft } from './quizDraft'

const KEY = draftKey(1, 2)

afterEach(() => vi.restoreAllMocks())

describe('quiz drafts', () => {
  it('keeps answers, the question reached and the exam-mode record', () => {
    saveDraft(KEY, { picks: [[0], 'half an answer'], step: 1, t: initialAway }, 1000)
    expect(loadDraft(KEY, 2, 2000)).toEqual({
      picks: [[0], 'half an answer'],
      step: 1,
      t: initialAway,
      savedAt: 1000,
    })
  })

  it('is per person and per quiz', () => {
    expect(draftKey(1, 2)).not.toBe(draftKey(3, 2))
    expect(draftKey(1, 2)).not.toBe(draftKey(1, 4))
  })

  it('ignores a draft that no longer fits the quiz, is too old or is garbage', () => {
    saveDraft(KEY, { picks: [[0]], step: 0 }, 0)
    expect(loadDraft(KEY, 2, 1)).toBeNull() // a different number of questions
    expect(loadDraft(KEY, 1, 15 * 24 * 60 * 60 * 1000)).toBeNull() // older than 14 days
    window.localStorage.setItem(KEY, '{not json')
    expect(loadDraft(KEY, 1)).toBeNull()
    window.localStorage.setItem(KEY, JSON.stringify({ v: 1, picks: [[-1]], savedAt: Date.now() }))
    expect(loadDraft(KEY, 1)).toBeNull()
  })

  it('keeps the saved question inside the quiz', () => {
    saveDraft(KEY, { picks: [[0], []], step: 9 })
    expect(loadDraft(KEY, 2)?.step).toBe(1)
  })

  it('is cleared, and never throws when storage is unavailable', () => {
    saveDraft(KEY, { picks: [[0]], step: 0 })
    clearDraft(KEY)
    expect(loadDraft(KEY, 1)).toBeNull()
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    expect(() => saveDraft(KEY, { picks: [[0]], step: 0 })).not.toThrow()
    expect(loadDraft(KEY, 1)).toBeNull()
  })
})
