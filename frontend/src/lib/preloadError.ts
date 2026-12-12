const KEY = 'lms:preload-reload-at'
/** Don't reload again within this long: a file that is really missing would loop otherwise. */
const QUIET_MS = 60_000

/** After a deploy, an open tab asks for screen code under file names that no longer exist and
 * Vite fires `vite:preloadError`. Reload once to pick up the new version; if that happened in
 * the last minute, let the error through to the page's own "Reload" message instead. */
export function reloadOnceOnPreloadError(
  target: Pick<Window, 'addEventListener'> = window,
  reload: () => void = () => window.location.reload(),
  storage: Pick<Storage, 'getItem' | 'setItem'> = window.sessionStorage,
  now: () => number = Date.now,
) {
  target.addEventListener('vite:preloadError', (event) => {
    const last = Number(storage.getItem(KEY) ?? 0)
    if (now() - last < QUIET_MS) return
    storage.setItem(KEY, String(now()))
    event.preventDefault()
    reload()
  })
}
