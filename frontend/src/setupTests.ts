import '@testing-library/jest-dom/vitest'

import { afterEach } from 'vitest'

// Quizzes keep unsent answers in localStorage; start every test from a clean browser.
afterEach(() => window.localStorage.clear())

// Admin and Studio are loaded on first use in the app (see App.tsx). Load them up front here,
// so a test's first wait isn't spent compiling a whole chunk.
await Promise.all([import('./features/admin/pages'), import('./features/studio/pages')])
