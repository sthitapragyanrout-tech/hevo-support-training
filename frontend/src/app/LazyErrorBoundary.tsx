import { Component, type ErrorInfo, type ReactNode } from 'react'

import { PageState } from '../components/PageState'
import { isChunkLoadError } from '../lib/chunkError'

interface Props {
  children: ReactNode
  /** Reload the page (a test passes its own). */
  reload?: () => void
}

interface State {
  error: unknown
}

/** Around a lazily loaded screen: if its code can't be downloaded, or it fails to show, say so
 * and offer a reload, instead of a blank page. React remembers a failed download, so only a
 * reload can fetch it again. */
export class LazyErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: unknown): State {
    return { error }
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    console.error('A screen failed to load', error, info.componentStack)
  }

  render() {
    const { error } = this.state
    if (error === null) return this.props.children
    const reload = this.props.reload ?? (() => window.location.reload())
    const updated = isChunkLoadError(error)
    return (
      <PageState
        kind="error"
        title={updated ? 'The app has been updated' : 'This page didn’t load'}
        onRetry={reload}
        retryLabel="Reload"
      >
        {updated
          ? 'Reload to get the latest version. Anything you’ve saved is kept.'
          : 'Something went wrong showing this page. Reloading usually fixes it.'}
      </PageState>
    )
  }
}
