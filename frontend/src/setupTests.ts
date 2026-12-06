import '@testing-library/jest-dom/vitest'

import { afterEach } from 'vitest'

// Quizzes keep unsent answers in localStorage; start every test from a clean browser.
afterEach(() => window.localStorage.clear())
