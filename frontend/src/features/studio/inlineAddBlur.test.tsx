import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { InlineAdd } from './InlineAdd'

function setup(onAdd = vi.fn(async () => {})) {
  render(
    <div>
      <InlineAdd label="Add lesson" placeholder="Lesson title" onAdd={onAdd} />
      <button type="button">Elsewhere</button>
    </div>,
  )
  fireEvent.click(screen.getByRole('button', { name: /Add lesson/ }))
  return { onAdd, field: screen.getByRole('textbox', { name: 'Add lesson' }) }
}

describe('leaving the title field', () => {
  it('with nothing typed closes it and adds nothing', () => {
    const { onAdd, field } = setup()
    fireEvent.blur(field, { relatedTarget: screen.getByRole('button', { name: 'Elsewhere' }) })
    expect(onAdd).not.toHaveBeenCalled()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Add lesson/ })).toBeInTheDocument()
  })

  it('with a title typed adds it once and closes', async () => {
    const { onAdd, field } = setup()
    fireEvent.change(field, { target: { value: '  Joins  ' } })
    await act(async () => {
      fireEvent.blur(field, { relatedTarget: screen.getByRole('button', { name: 'Elsewhere' }) })
    })
    expect(onAdd).toHaveBeenCalledTimes(1)
    expect(onAdd).toHaveBeenCalledWith('Joins')
    await waitFor(() => expect(screen.queryByRole('textbox')).not.toBeInTheDocument())
  })

  it('to the field’s own Add button doesn’t save on the way', async () => {
    const { onAdd, field } = setup()
    fireEvent.change(field, { target: { value: 'Joins' } })
    const add = screen.getByRole('button', { name: 'Add' })
    fireEvent.blur(field, { relatedTarget: add })
    expect(onAdd).not.toHaveBeenCalled()
    await act(async () => {
      fireEvent.click(add)
    })
    expect(onAdd).toHaveBeenCalledTimes(1)
  })

  it('a failed save stays open with the reason', async () => {
    const { field } = setup(
      vi.fn(async () => {
        throw new Error('Only a draft can be changed.')
      }),
    )
    fireEvent.change(field, { target: { value: 'Joins' } })
    await act(async () => {
      fireEvent.blur(field, { relatedTarget: null })
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('Only a draft can be changed.')
    expect(screen.getByRole('textbox')).toHaveValue('Joins')
  })

  it('Escape still throws away what was typed', () => {
    const { onAdd, field } = setup()
    fireEvent.change(field, { target: { value: 'Joins' } })
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(onAdd).not.toHaveBeenCalled()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  })
})
