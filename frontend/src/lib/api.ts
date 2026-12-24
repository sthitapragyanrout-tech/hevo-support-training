export interface User {
  id: number
  username: string
  email: string
  employee_id: string | null
  must_change_password: boolean
  /** True only when the server is enforcing a change *and* this account owes one. */
  password_change_required?: boolean
  /** Break-glass access to Django Admin; shown only to superusers. */
  is_superuser?: boolean
  roles: string[]
  /** Actions the server says this user may perform (from `can()`), e.g.
   * "catalog.author_content". Drives which UI is shown; the server still enforces. */
  capabilities: string[]
  /** Where Debug Lab (the separate simulation app) is served; empty when it isn't set up. */
  debug_lab_url?: string
}

interface SessionResponse {
  authenticated: boolean
  user: User | null
}

export class ApiError extends Error {
  status: number
  /** The response body, for the few callers that need more than the message. */
  body: unknown

  constructor(status: number, message: string, body: unknown = null) {
    super(message)
    this.status = status
    this.body = body
    this.name = 'ApiError'
  }
}

export function getCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp('(?:^|; )' + name + '=([^;]*)'))
  return match ? decodeURIComponent(match[1]) : null
}

/** DRF returns `{detail}` for most errors and `{field: [messages]}` for
 * validation errors; show whichever human sentence is there. */
function describeError(body: unknown, fallback: string): string {
  if (body && typeof body === 'object') {
    const record = body as Record<string, unknown>
    if (typeof record.detail === 'string') return record.detail
    for (const [field, value] of Object.entries(record)) {
      const message = Array.isArray(value) ? value[0] : value
      if (typeof message === 'string') return field === 'non_field_errors' ? message : `${field}: ${message}`
    }
  }
  return fallback
}

const signedOutListeners = new Set<() => void>()

/** Run `listener` whenever the server says a request wasn't signed in: the session ended (or
 * an admin ended it) while the page was open. Returns a function that stops listening. */
export function onSignedOut(listener: () => void): () => void {
  signedOutListeners.add(listener)
  return () => {
    signedOutListeners.delete(listener)
  }
}

const notFoundListeners = new Set<() => void>()

/** Run `listener` whenever the server answers "not found": what this page shows may no longer be
 * this person's (see `useCourseMoved`). Returns a function that stops listening. */
export function onNotFound(listener: () => void): () => void {
  notFoundListeners.add(listener)
  return () => {
    notFoundListeners.delete(listener)
  }
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = (options.method ?? 'GET').toUpperCase()
  const headers = new Headers(options.headers)
  // A FormData body sets its own multipart boundary header.
  if (!(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')

  // Django's CSRF middleware requires this on every unsafe-method request
  // once a csrftoken cookie exists (set by GET /session/ on app load).
  if (method !== 'GET' && method !== 'HEAD') {
    const csrfToken = getCookie('csrftoken')
    if (csrfToken) headers.set('X-CSRFToken', csrfToken)
  }

  const response = await fetch(path, {
    ...options,
    method,
    headers,
    credentials: 'same-origin',
  })

  if (!response.ok) {
    let body: unknown = null
    try {
      body = await response.json()
    } catch {
      // no JSON body — fall back to statusText
    }
    if (response.status === 403 && (body as { signed_out?: unknown } | null)?.signed_out === true) {
      signedOutListeners.forEach((listener) => listener())
    }
    if (response.status === 404) notFoundListeners.forEach((listener) => listener())
    const fallback = response.statusText || `The request failed (${response.status}).`
    throw new ApiError(response.status, describeError(body, fallback), body)
  }

  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export type NodeKind = 'course' | 'segment' | 'topic' | 'subtopic'

export interface ActivitySummary {
  id: number
  activity_type: string
  title: string
  is_required: boolean
  points: number
  order: number
  /** Tries allowed for scored activities; 0 means unlimited. */
  max_attempts: number
  /** Only the keys a learner may see (a reading's link, never a quiz key). */
  config: Record<string, unknown>
  /** Can the learner finish this kind of activity today? */
  completable: boolean
}

export interface TreeNode {
  id: number
  kind: NodeKind
  title: string
  slug: string
  description: string
  is_required: boolean
  estimated_minutes: number | null
  activities: ActivitySummary[]
  children: TreeNode[]
}

export interface CourseSummary {
  id: number
  course_id: number
  title: string
  description: string
  version: number
  published_at: string | null
}

export interface CourseTree {
  id: number
  course_id: number
  version: number
  published_at: string | null
  learning_order?: 'free' | 'sequential'
  root: TreeNode | null
}

export const catalogApi = {
  courses: () => request<CourseSummary[]>('/api/v1/catalog/courses/'),
  course: (id: number | string) => request<CourseTree>(`/api/v1/catalog/courses/${id}/`),
  /** The list, each course's tree and its progress in one response (what `courses`, `course` and
   * `progressApi.course` give separately): one round trip instead of two. */
  myCourses: () =>
    request<{ course: CourseSummary; tree: CourseTree; progress: CourseProgressPayload }[]>(
      '/api/v1/catalog/my-courses/',
    ),
}

export const authApi = {
  session: () => request<SessionResponse>('/api/v1/auth/session/'),
  login: (login: string, password: string) =>
    request<{ user: User }>('/api/v1/auth/login/', {
      method: 'POST',
      body: JSON.stringify({ login, password }),
    }),
  logout: () => request<void>('/api/v1/auth/logout/', { method: 'POST' }),
  changePassword: (current_password: string, new_password: string) =>
    request<{ user: User }>('/api/v1/auth/password/', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password }),
    }),
}

/** `exhausted`: a scored activity whose attempts are all used without a pass. `submitted`: a
 * scheduled quiz is finished but its results are held (neither passed nor not passed, yet). */
export type ActivityState = 'started' | 'completed' | 'exhausted' | 'submitted'

/** What the learner has done on a scored activity so far. */
/** Where a scheduled quiz's held results stand for the learner. */
export type ReleaseStage = 'submitted' | 'review' | 'published'

export interface AttemptSummary {
  count: number
  /** Null while a scheduled quiz's results are held. */
  best_score: number | null
  last_score: number | null
  /** A scheduled quiz whose results aren't published yet: nothing about the score is sent. */
  held?: boolean
  stage?: ReleaseStage
  /** Null when attempts are unlimited. */
  attempts_left: number | null
  /** A try whose written answers are waiting to be marked: taken, but with no score yet. */
  pending?: boolean
}

export interface CourseProgressPayload {
  completed_lessons: number[]
  /** Lessons the learner has moved past on the strength of work handed in for a mentor's
   * rating: open for what follows, but not complete until it passes. */
  awaiting_review_lessons?: number[]
  activities: Record<string, ActivityState>
  attempts: Record<string, AttemptSummary>
  /** Whether this server lets a learner wipe their own quiz attempts (testing). */
  can_reset_attempts: boolean
  /** `sequential`: lessons unlock in order. `free`: everything is open. */
  learning_order?: 'free' | 'sequential'
  /** Locked lessons only: what to finish first (both null when that isn't shown yet). */
  locked?: Record<
    string,
    {
      blocked_by: number | null
      blocked_by_title: string | null
      /** Set when the lesson waits for its week to open (a weekly schedule): that day. */
      opens_on?: string
    }
  >
  /** The learner's weeks, when the course has a weekly schedule. */
  schedule?: WeekPlan
  /** Live sessions they see (absent when there are none). Never counted in progress. */
  live_sessions?: LearnerLiveSession[]
  /** The first open, unfinished lesson (required ones first). */
  next_lesson_id?: number | null
  /** Everything open is done and what comes next isn't shown yet. */
  caught_up?: boolean
  /** Lessons left open while a quiz in them needs another try (failed, tries left). */
  retake_lessons?: number[]
  /** Videos the learner has started: how much of each they've verifiably watched. */
  watch?: Record<string, WatchSummary>
  /** Practice tickets the learner has opened: the one in progress and the last finished. */
  sim?: Record<string, SimSummary>
  /** Mentor-rated simulations the learner has opened: where their work stands. */
  rated?: Record<string, RatedSummary>
  /** Scheduled quizzes with an attempt in progress or an unlock (absent when there are none). */
  quiz_runs?: Record<string, QuizRunSummary>
  /** Debug Lab activities, from what Debug Lab last reported (absent until it is connected). */
  debug_lab?: Record<string, DebugLabItem>
}

/** A scheduled quiz, as far as the course page needs to know. */
export interface QuizRunSummary {
  in_progress: boolean
  deadline: string | null
  unlocked_until: string | null
  /** An administrator paused the attempt in progress. */
  paused?: boolean
  /** An administrator withdrew the last attempt (it didn't count); until they start again. */
  withdrawn?: boolean
}

/** How a scheduled quiz's last attempt ended, as the learner is told. */
export type RunEnd = 'submitted' | 'time_up' | 'ended' | 'withdrawn'

/** What the learner's screen checks every few seconds while an attempt is open. */
export interface QuizRunState {
  state: 'running' | 'paused' | 'none'
  deadline: string | null
  paused_at: string | null
  /** Why it is paused: an admin paused it, or the quiz was hidden (the screen says it neutrally). */
  paused_reason?: 'admin' | 'hidden' | null
  server_now: string
  last_end: { how: RunEnd; at: string } | null
}

/** An attempt in progress at a scheduled quiz: the questions are handed out only here. */
export interface QuizRun {
  started_at: string
  /** null: an untimed attempt. */
  deadline: string | null
  /** The server's clock when it answered, so the countdown is right whatever the device says. */
  server_now: string
  questions: Record<string, unknown>[]
  answers: Answer[]
  /** An administrator paused it: no answering until it is resumed. */
  paused_at?: string | null
}

export type RatedStatus =
  | 'not_opened'
  | 'not_submitted'
  | 'waiting'
  | 'changes_requested'
  | 'passed'
  | 'waived'
  | 'not_passed'

export interface RatedSummary {
  status: RatedStatus
  revisions: number
  due_at: string | null
  overdue: boolean
  /** The latest rating, out of 5 (never a percentage). */
  last_score: number | null
  /** What the next lesson waits for: handing the work in, or a passing rating. */
  holds_next: 'submit' | 'pass'
}

export interface SimSummary {
  live: { id: number; state: 'open' | 'finishing' } | null
  last_finished: number | null
  /** Questions the learner has passed on. */
  skips_used: number
  /** Their average over finished tickets, scaled 0–1 (×5 for "out of 5"). */
  average: number | null
}

/** One incident as Debug Lab reported it. `score`/`max` only when scores may be shown. */
export interface DebugLabIncident {
  id: string
  title: string
  status: string
  score?: number | null
  max?: number
  /** Minutes from the incident starting to the write-up being submitted. */
  minutes?: number | null
  /** Minutes Hevo took to show the problem before that (staff only; null if the learner didn't say). */
  wait_minutes?: number | null
  /** That incident's average across interns (staff only; null until 3 have finished). */
  avg_minutes?: number | null
  pace?: 'faster' | 'average' | 'slower' | null
  submitted_at: string | null
  graded_at: string | null
}

/** A Debug Lab activity's standing: incidents submitted of those switched on, and the
 * trainer's score once something is graded (null for learners unless Debug Lab shows it). */
export interface DebugLabItem {
  source: string
  part: string
  source_label: string
  part_label: string
  status: 'complete' | 'in_progress' | 'not_started' | 'not_open'
  done: number
  /** Null until Debug Lab has reported anything for this person. */
  total: number | null
  graded: number
  score: number | null
  scores_visible: boolean
  incidents: DebugLabIncident[]
  updated_at: string | null
}

export interface WatchSummary {
  watched_fraction: number
  position: number
}

/** One heartbeat from the player: what it played since the last one. The
 * server decides what counts and whether the video is finished. */
export interface WatchBody {
  session_id: string
  seq: number
  /** Stretches of the video played at a credited speed, in seconds, sorted and disjoint. */
  ranges: [number, number][]
  position: number
  rate: number
  hidden_seconds: number
  /** Only for embedded players, whose length the server can't know. */
  duration?: number
}

export interface WatchReply {
  state: ActivityState | null
  completed: boolean
  watched_fraction: number
  needed_fraction: number
  position: number
  duration: number | null
  accepted_seconds: number
}

/** Per-question feedback. The key and explanation arrive only once the quiz
 * is passed or the last attempt is spent. */
export interface QuestionReview {
  /** Absent on a choice question from a quiz without written answers. */
  kind?: 'choice' | 'written'
  /** Null while written answers in the same attempt wait to be marked. */
  correct?: boolean | null
  correct_answers?: number[]
  explanation?: string
  /** Written questions: the learner's own text, what it is worth, and (once marked) the marks
   * and the marker's comment; the reference answer only when the server reveals it. */
  answer?: string
  max?: number
  marks?: number | null
  comment?: string
  pending?: boolean
  reference_answer?: string
  key_points?: string
}

/** One answer: the choice indexes picked, or the text written. */
export type Answer = number[] | string

export interface AttemptResult {
  state: ActivityState
  passed: boolean
  /** Null while written answers wait to be marked. */
  score: number | null
  /** True while written answers wait to be marked: no score of any kind is shown yet. */
  pending?: boolean
  /** Null while written answers wait to be marked (no partial score). */
  correct: number | null
  total: number | null
  /** Questions that had to be right to pass (unknown when reloading an old try). */
  needed: number | null
  attempts_left: number | null
  /** What the learner answered: choice indexes, or the written text, per question. */
  picks: Answer[]
  review: QuestionReview[]
  history: AttemptHistoryRow[]
  /** A scheduled quiz's questions (the course page doesn't carry them), from the review stage. */
  questions?: Record<string, unknown>[]
  /** A scheduled quiz whose results are held: only the stage is known (and, in review, `picks`). */
  held?: boolean
  stage?: ReleaseStage
}

/** One try, as listed under "Your attempts". */
export interface AttemptHistoryRow {
  number: number
  score: number
  correct: number
  total: number
  passed: boolean
  submitted_at: string
}

/** A learner's weeks on a course with a weekly schedule, counted from their start date.
 * Days are calendar days ("2026-12-15"). Weeks whose modules are all switched off for them are
 * left out, so their numbers run 1, 2, 3… */
export interface WeekPlan {
  starts_on: string
  /** The latest week open to them (null before the first opens). */
  current: number | null
  weeks: {
    number: number
    opens_on: string
    ends_on: string
    open: boolean
    modules: number[]
    /** The course's own week number (theirs skip weeks with nothing for them). */
    course_week?: number
    /** Kept only for live sessions: no modules for them in it. */
    sessions_only?: boolean
    /** Live sessions placed in this week. */
    sessions?: number[]
  }[]
}

/** A link or recording before or after a live session, or (after) one of the course's own
 * quizzes or mentor-rated activities. */
export interface LiveMaterial {
  id: number
  kind: 'link' | 'video' | 'activity'
  title: string
  when: 'before' | 'after'
  url?: string
  /** An external link's line of explanation. */
  description?: string
  media_asset?: number
  video_url?: string
  poster_url?: string | null
  duration_seconds?: number | null
  /** An activity link: the learner's own copy, its lesson, and where they stand with it. */
  activity_id?: number
  activity_type?: 'mcq' | 'manual_sim'
  lesson_id?: number
  state?: SessionLinkState
  /** Why its lesson isn't open yet (as on the course page). */
  lock?: { blocked_by: number | null; blocked_by_title: string | null; opens_on: string | null }
  opens_at?: string
  closes_at?: string
}

/** Where a learner stands with a quiz or activity linked under a session's After. */
export type SessionLinkState =
  | 'open'
  | 'locked'
  | 'read_only'
  | 'results_only'
  | 'not_open'
  | 'closed'

/** A live session the learner sees, and where it goes on the course page. */
export interface LearnerLiveSession {
  id: number
  title: string
  starts_at: string
  ends_at: string
  status: 'upcoming' | 'in_progress' | 'ended'
  trainer: { id: number | null; name: string } | null
  /** Only until the session ends. */
  join_url: string | null
  before: LiveMaterial[]
  after: LiveMaterial[]
  /** Shown after this module (they have it). */
  module_id: number | null
  /** Else in this week of their schedule; neither: the separate list. */
  week: number | null
}

/** One course in the learner's own progress report (facts only: no overall score or rank). */
export interface ProgressCourse {
  course_id: number
  version_id: number
  title: string
  lessons_total: number
  lessons_done: number
  /** Lessons moved past while written answers or work wait to be marked. */
  lessons_awaiting_review: number
  /** True once they have done anything in the course (opened a lesson, tried a quiz). */
  started: boolean
  next_lesson: { id: number; title: string } | null
  /** Everything open is done; what comes next isn't shown yet. */
  caught_up?: boolean
  /** With a weekly schedule: their weeks, and how many lessons are open to them so far. */
  schedule?: WeekPlan
  lessons_so_far?: number
  /** The course's modules in order (switched-off and empty ones left out). */
  modules: ProgressModule[]
  quizzes: ProgressQuiz[]
  practice: ProgressTicket[]
  rated: ProgressRated[]
  /** Debug Lab activities (absent from older payloads). */
  debug_lab?: ProgressDebugLab[]
  certification: ProgressCertification
}

/** Where the learner stands against the course's certificate. */
export type ProgressCertification =
  | { enabled: false; certificate: ProgressCertificate | null }
  | {
      enabled: true
      /** Whole percent. */
      threshold: number
      /** The course score so far, 0–1; null until something counted has a score. */
      score: number | null
      /** Kinds of work that count but have no result yet. */
      missing: ('quiz' | 'practice' | 'rated' | 'debug_lab')[]
      eligible: boolean
      certificate: ProgressCertificate | null
    }

/** The certificate page: what is printed on it. */
export interface CertificateView {
  code: string
  name: string
  employee_id: string | null
  course_title: string
  course_id: number
  issued_at: string
  score: number | null
  threshold: number
  revoked: boolean
}

export const certificatesApi = {
  get: (code: string) =>
    request<CertificateView>(`/api/v1/certificates/${encodeURIComponent(code)}/`),
}

export interface ProgressCertificate {
  id: number
  code: string
  issued_at: string
  score: number | null
}

export interface ProgressModule {
  id: number
  title: string
  lessons_total: number
  lessons_done: number
  lessons_awaiting_review: number
  state: 'done' | 'in_progress' | 'not_started'
  /** The course's next lesson, when it is in this module. */
  next_lesson: { id: number; title: string } | null
  /** Every lesson in the module, in order. */
  lessons: ProgressLesson[]
}

export interface ProgressLesson {
  id: number
  title: string
  required: boolean
  /** `retake`: open but not complete, a quiz in it needs another try. */
  state: 'done' | 'retake' | 'awaiting_review' | 'next' | 'not_started'
}

interface ProgressItem {
  activity_id: number
  lesson_id: number
  lesson_title: string
  title: string
  required: boolean
}

export interface ProgressQuiz extends ProgressItem {
  status: 'not_started' | 'in_progress' | 'passed' | 'not_passed' | 'awaiting_review' | 'submitted'
  /** Tries taken, including one still waiting for its written answers to be marked. */
  attempts_used: number
  /** 0 = unlimited. */
  max_attempts: number
  /** Scores are 0–1; null until something has been scored. */
  best: number | null
  latest: number | null
}

export interface ProgressTicket extends ProgressItem {
  finished: number
  /** Out of 5, never a percentage; null before a ticket is finished. */
  average: number | null
  recent: { at: string; score: number }[]
  in_progress: boolean
}

export interface ProgressRated extends ProgressItem {
  status: string
  revisions: number
  due_at: string | null
  overdue: boolean
  feedback: string | null
  rated_at: string | null
}

export interface ProgressDebugLab extends ProgressItem, DebugLabItem {}

export interface AttemptReport {
  history: AttemptHistoryRow[]
  latest: AttemptResult | null
}

const progress = (path: string) => `/api/v1/progress/${path}`

/** One notification for the signed-in person: something changed, or something is waiting. */
export interface AppNotification {
  id: number
  kind: string
  title: string
  body: string
  /** An in-app path ("/courses/1"), or empty. */
  link: string
  created_at: string
  read: boolean
}

export interface NotificationPage {
  results: AppNotification[]
  count: number
  page: number
  pages: number
  unread_count: number
}

const notifications = (path: string) => `/api/v1/notifications/${path}`

export const notificationsApi = {
  list: (q: { unread?: boolean; page?: number; page_size?: number } = {}) => {
    const params = new URLSearchParams()
    if (q.unread) params.set('unread', '1')
    if (q.page) params.set('page', String(q.page))
    if (q.page_size) params.set('page_size', String(q.page_size))
    const query = params.toString()
    return request<NotificationPage>(notifications('') + (query ? `?${query}` : ''))
  },
  /** The light call the header bell polls. */
  unreadCount: () => request<{ unread_count: number }>(notifications('unread-count/')),
  read: (id: number) =>
    request<AppNotification & { unread_count: number }>(notifications(`${id}/read/`), {
      method: 'POST',
    }),
  readAll: () => request<{ unread_count: number }>(notifications('read-all/'), { method: 'POST' }),
}

/** One time the learner left a quiz with copy and paste turned off: "tab" when the page was
 * hidden (another tab, minimised), "window" when it stayed visible but lost focus. */
export interface AwayTrip {
  kind: 'tab' | 'window'
  ms: number
  /** The 1-based number of the question on screen. */
  question: number
}

/** Sent with an attempt at a quiz with copy and paste turned off. */
export interface AttemptSession {
  trips: AwayTrip[]
  /** A scheduled quiz: a random id for this opening of the attempt, so the server keeps the trips
   * of every earlier opening (a reload starts a new one). */
  page?: string
}

export interface MovedTo {
  version_id: number
  /** The same lesson there; null when it has none this person can open. */
  lesson_id: number | null
}

export const progressApi = {
  summary: () => request<{ courses: ProgressCourse[] }>(progress('summary/')),
  course: (versionId: number | string) =>
    request<CourseProgressPayload>(progress(`courses/${versionId}/`)),
  /** After a course page is refused: the version this person was moved to, if they were. */
  movedTo: (versionId: number | string, lessonId: string | null) =>
    request<{ moved_to: MovedTo | null }>(
      progress(`courses/${versionId}/moved/${lessonId ? `?lesson=${lessonId}` : ''}`),
    ),
  /** `attempt`: a quiz attempt is beginning (the server notes its settings until submit). A
   * scheduled quiz answers with its run (the questions and deadline). */
  startActivity: (id: number, opts: { attempt?: boolean } = {}) =>
    request<{ state: ActivityState; run?: QuizRun }>(progress(`activities/${id}/start/`), {
      method: 'POST',
      ...(opts.attempt ? { body: JSON.stringify({ attempt: true }) } : {}),
    }),
  completeActivity: (id: number) =>
    request<{ state: ActivityState }>(progress(`activities/${id}/complete/`), { method: 'POST' }),
  uncompleteActivity: (id: number) =>
    request<{ state: ActivityState | null }>(progress(`activities/${id}/complete/`), {
      method: 'DELETE',
    }),
  /** `auto`: a scheduled quiz's countdown reached zero. The server refuses it (409, `not_due`,
   * with the deadline) if an admin has given more time since. */
  submitAttempt: (id: number, answers: Answer[], session?: AttemptSession, auto = false) =>
    request<AttemptResult>(progress(`activities/${id}/attempts/`), {
      method: 'POST',
      body: JSON.stringify({ answers, ...(session ? { session } : {}), ...(auto ? { auto } : {}) }),
    }),
  attempts: (id: number) => request<AttemptReport>(progress(`activities/${id}/attempts/`)),
  /** A scheduled quiz's attempt in progress (any device). */
  run: (id: number) => request<QuizRun>(progress(`activities/${id}/run/`)),
  /** Is the open attempt still running, paused, or over (and how)? Not a reopen. */
  runState: (id: number) => request<QuizRunState>(progress(`activities/${id}/run/state/`)),
  saveRun: (id: number, answers: Answer[], session?: AttemptSession) =>
    request<{ saved_at: string; deadline: string | null }>(progress(`activities/${id}/run/`), {
      method: 'PUT',
      body: JSON.stringify(session ? { answers, session } : { answers }),
    }),
  resetAttempts: (id: number) =>
    request<void>(progress(`activities/${id}/attempts/`), { method: 'DELETE' }),
  watchState: (id: number) => request<WatchReply>(progress(`activities/${id}/watch/`)),
  /** `keepalive` lets the last heartbeat survive the page closing. */
  watch: (id: number, body: WatchBody, keepalive = false) =>
    request<WatchReply>(progress(`activities/${id}/watch/`), {
      method: 'POST',
      body: JSON.stringify(body),
      keepalive,
    }),
  completeLesson: (id: number) =>
    request<{ completed: boolean }>(progress(`lessons/${id}/complete/`), { method: 'POST' }),
  uncompleteLesson: (id: number) =>
    request<void>(progress(`lessons/${id}/complete/`), { method: 'DELETE' }),
}


// ------------------------------------------------------------ practice tickets

export interface SimThreadItem {
  seq: number
  role: 'customer' | 'intern'
  text: string
  at: string
  kind: 'message' | 'nudge' | 'close'
  /** Replies only: `sending` until the customer has answered. */
  status?: 'sending' | 'sent' | 'failed'
  error?: string
}

export interface SimMetric {
  key: string
  label: string
  raw: number
  max: number
  feedback: string
  /** What the number rests on: only some metrics are checked, others are an AI's opinion. */
  basis: 'model_judgment' | 'deterministic' | 'link_check' | 'link_check+model_relevance' | 'grounded'
}

export interface SimResult {
  score: { raw: number; max: number; scaled: number }
  pass_mark: { raw: number; scaled: number }
  passed: boolean
  metrics: SimMetric[]
  narrative: { strengths: string; weaknesses: string; overall: string } | null
  grounded: boolean
  exchanges: number
  avg_tat_seconds: number
  attempts_left?: number | null
  attempt?: number
  preview?: boolean
  /** `completed` once the quota is met. */
  state?: string
  /** How many scored tickets are done, out of how many are needed to complete. */
  quota?: { done: number; required: number }
}

/** What a trainer's transcript adds. The server never sends these to a learner. */
export interface TrainerSimResult extends SimResult {
  needs_review?: boolean
  review_reasons?: string[]
  scenario_ref?: { topic: string; persona_type: string; issue_summary: string }
}

export interface SimSession {
  id: number
  activity_id: number
  state: 'open' | 'finishing' | 'finished' | 'abandoned'
  preview: boolean
  subject: string
  thread: SimThreadItem[]
  can_reply: boolean
  waiting_for_customer: boolean
  failed: boolean
  failed_message: string
  exchanges: number
  max_exchanges: number
  started_at: string
  customer_waiting_since: string | null
  feedback_pending: boolean
  abandoned_reason: string
  result: SimResult | null
}

const sim = (path: string) => `/api/v1/sim/${path}`
const post = (body?: unknown): RequestInit => ({
  method: 'POST',
  body: body === undefined ? undefined : JSON.stringify(body),
})

export type SkipReason = 'duplicate' | 'unclear' | 'not_relevant'

export const simApi = {
  start: (activityId: number) => request<SimSession>(sim(`activities/${activityId}/sessions/`), post()),
  preview: (activityId: number) => request<SimSession>(sim(`activities/${activityId}/preview/`), post()),
  get: (id: number) => request<SimSession>(sim(`sessions/${id}/`)),
  send: (id: number, text: string, clientId: string) =>
    request<SimSession>(sim(`sessions/${id}/messages/`), post({ text, client_id: clientId })),
  retry: (id: number) => request<SimSession>(sim(`sessions/${id}/retry/`), post()),
  finish: (id: number) => request<SimSession>(sim(`sessions/${id}/finish/`), post()),
  skip: (id: number, reason: SkipReason) =>
    request<SimSession>(sim(`sessions/${id}/skip/`), post({ reason })),
  scenarioCount: (persona: string, topics: string[]) =>
    request<{ count: number }>(
      sim(`scenario-count/?persona=${encodeURIComponent(persona)}&topics=${encodeURIComponent(topics.join(','))}`),
    ),
}


// ----------------------------------------------------------- mentor-rated simulations

export interface RatedFile {
  id: string
  name: string
  type: string
  size_bytes: number
  url: string
  inline: boolean
}

export interface RatedScore {
  key: string
  label: string
  score: number
  max: number
  feedback: string
}

export interface RatedRating {
  raw_score: number
  passed: boolean
  comment: string
  rated_at: string | null
  mentor: string | null
  scores: RatedScore[]
}

export interface RatedRevision {
  id: number
  revision: number
  state: 'submitted' | 'rated' | 'withdrawn'
  submitted_at: string
  late: boolean
  answer: string
  links: string[]
  files: RatedFile[]
  /** When a mentor is expected to have reviewed it (only while it waits). */
  expected_by: string | null
  rating: RatedRating | null
}

export interface RatedCriterion {
  key: string
  label: string
  description: string
}

export interface RatedView {
  activity: { id: number; title: string }
  config: {
    scenario: string
    handin: string
    criteria: RatedCriterion[]
    pass_rule: string
    min_each: number
    allow_files: boolean
    due_days: number
    revision_days: number
    review_hours: number
  }
  limits: {
    max_files: number
    max_file_mb: number
    max_total_mb: number
    types: string[]
    allowed: boolean
    max_answer_chars: number
    max_links: number
  }
  case: {
    status: RatedStatus
    due_at: string | null
    due_basis: 'initial' | 'revision' | 'extended' | null
    overdue: boolean
    revisions: number
    can_submit: boolean
    can_withdraw: boolean
    closed_at: string | null
  }
  revisions: RatedRevision[]
}

const rated = (path: string) => `/api/v1/rated-sims/${path}`

export const ratedApi = {
  get: (activityId: number) => request<RatedView>(rated(`activities/${activityId}/`)),
  open: (activityId: number) => request<RatedView>(rated(`activities/${activityId}/open/`), post()),
  /** Multipart: the answer, links and files go in one request, so nothing is half-saved. */
  submit: (activityId: number, form: FormData) =>
    request<RatedView>(rated(`activities/${activityId}/submissions/`), {
      method: 'POST',
      body: form,
    }),
  withdraw: (submissionId: number) =>
    request<RatedView>(rated(`submissions/${submissionId}/withdraw/`), post()),
}
