import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { DebugLabEditor } from './DebugLabEditor'
import type { AuthActivity } from './types'

function mount(config: Record<string, unknown>) {
  const save = vi.fn(async () => {})
  const activity: AuthActivity = {
    id: 31,
    activity_type: 'debug_lab',
    title: 'MySQL incidents',
    config,
    is_required: true,
    points: 0,
    max_attempts: 0,
    mastery_threshold: null,
    order: 0,
    needs_setup: false,
    completable: true,
  }
  render(<DebugLabEditor activity={activity} disabled={false} save={save} />)
  return save
}

describe('Debug Lab editor', () => {
  it('picks a source and part by name', async () => {
    const save = mount({ source: 'mysql', part: 'A' })
    expect(screen.getByLabelText('Source')).toHaveDisplayValue('MySQL')
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Level'), { target: { value: 'B' } })
    })
    expect(save).toHaveBeenCalledWith({ config: { source: 'mysql', part: 'B' } })
  })

  it('moves to Part A for a source that only has Part A', async () => {
    const save = mount({ source: 'postgres', part: 'B' })
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Source'), { target: { value: 's3' } })
    })
    expect(save).toHaveBeenCalledWith({ config: { source: 's3', part: 'A' } })
  })

  it('offers no Part B where Debug Lab has none', () => {
    mount({ source: 'gsheets', part: 'A' })
    expect(screen.getByRole('option', { name: 'Level 2: Debug with internal tools' })).toBeDisabled()
  })
})
