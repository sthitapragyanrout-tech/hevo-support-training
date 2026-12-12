import { fireEvent, render, screen } from '@testing-library/react'
import { lazy, Suspense } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { reloadOnceOnPreloadError } from '../lib/preloadError'
import { isChunkLoadError } from '../lib/chunkError'
import { LazyErrorBoundary } from './LazyErrorBoundary'

afterEach(() => vi.restoreAllMocks())

function Broken({ error }: { error: Error }): never {
  throw error
}

describe('A screen whose code fails to load', () => {
  it('says the app was updated and offers a reload, instead of a blank page', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const Page = lazy(() =>
      Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/x.js')),
    )
    const reload = vi.fn()
    render(
      <LazyErrorBoundary reload={reload}>
        <Suspense fallback={<p>Loading</p>}>
          <Page />
        </Suspense>
      </LazyErrorBoundary>,
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('The app has been updated')
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }))
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('any other failure gets a plain message and the same reload', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    render(
      <LazyErrorBoundary reload={vi.fn()}>
        <Broken error={new Error('boom')} />
      </LazyErrorBoundary>,
    )
    expect(screen.getByRole('alert')).toHaveTextContent('This page didn’t load')
    expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  })

  it('tells download failures from other errors', () => {
    expect(isChunkLoadError(new TypeError('Importing a module script failed.'))).toBe(true)
    expect(isChunkLoadError(new Error('Cannot read properties of undefined'))).toBe(false)
  })
})

describe('Vite’s preload error', () => {
  function setup(start = 1_000_000) {
    const target = new EventTarget()
    const store = new Map<string, string>()
    const storage = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    }
    let clock = start
    const reload = vi.fn()
    reloadOnceOnPreloadError(target as unknown as Window, reload, storage, () => clock)
    const fire = () => {
      const event = new Event('vite:preloadError', { cancelable: true })
      target.dispatchEvent(event)
      return event
    }
    return { reload, fire, later: (ms: number) => (clock += ms) }
  }

  it('reloads once to pick up the new version', () => {
    const { reload, fire } = setup()
    expect(fire().defaultPrevented).toBe(true)
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('doesn’t reload again within a minute, so a missing file can’t loop', () => {
    const { reload, fire, later } = setup()
    fire()
    later(5_000)
    const second = fire()
    expect(reload).toHaveBeenCalledTimes(1)
    expect(second.defaultPrevented).toBe(false) // left to the page's own Reload message
    later(60_000)
    fire()
    expect(reload).toHaveBeenCalledTimes(2)
  })
})
