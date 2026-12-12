import { type ComponentType, lazy, type ReactNode, Suspense } from 'react'
import { Link, Navigate, Outlet, Route, Routes } from 'react-router-dom'

import { AppShell } from './app/AppShell'
import { LazyErrorBoundary } from './app/LazyErrorBoundary'
import { PageState } from './components/PageState'
import { ProtectedRoute } from './app/ProtectedRoute'
import { LoginPage } from './features/auth/LoginPage'
import { CourseLandingPage } from './features/catalog/CourseLandingPage'
import { CourseLayout } from './features/catalog/CourseLayout'
import { CourseListPage } from './features/catalog/CourseListPage'
import { CourseRoute } from './features/catalog/CourseRoute'
import { LessonPage } from './features/catalog/LessonPage'
import { ChangePasswordPage } from './features/account/ChangePasswordPage'
import { ProgressPage } from './features/catalog/ProgressPage'
import { CertificatePage } from './features/certificates/CertificatePage'
import { NotificationsPage } from './features/notifications/NotificationsPage'
import { RequireCapability } from './lib/capabilities'
import { CAN } from './lib/capabilityKeys'

/** Admin and Studio load on first use, so a learner never downloads them. */
const adminPages = () => import('./features/admin/pages')
const studioPages = () => import('./features/studio/pages')
type Pages = Record<string, ComponentType>
function page(load: () => Promise<unknown>, name: string) {
  return lazy(() => load().then((m) => ({ default: (m as Pages)[name] })))
}
const AdminIndex = page(adminPages, 'AdminIndex')
const AdminLayout = page(adminPages, 'AdminLayout')
const AuditPage = page(adminPages, 'AuditPage')
const CourseDetailPage = page(adminPages, 'CourseDetailPage')
const LiveSessionPage = page(adminPages, 'LiveSessionPage')
const LiveSessionsPage = page(adminPages, 'LiveSessionsPage')
const CoursesPage = page(adminPages, 'CoursesPage')
const LearnerDetailPage = page(adminPages, 'LearnerDetailPage')
const DashboardPage = page(adminPages, 'DashboardPage')
const EnrollmentsPage = page(adminPages, 'EnrollmentsPage')
const PracticeScenariosPage = page(adminPages, 'PracticeScenariosPage')
const ProgramsPage = page(adminPages, 'ProgramsPage')
const QuizReviewPage = page(adminPages, 'QuizReviewPage')
const RatingPage = page(adminPages, 'RatingPage')
const RatingsPage = page(adminPages, 'RatingsPage')
const QuizDetailPage = page(adminPages, 'QuizDetailPage')
const QuizzesPage = page(adminPages, 'QuizzesPage')
const RolesPage = page(adminPages, 'RolesPage')
const SignInsPage = page(adminPages, 'SignInsPage')
const SimTranscriptPage = page(adminPages, 'SimTranscriptPage')
const UserDetailPage = page(adminPages, 'UserDetailPage')
const UsersPage = page(adminPages, 'UsersPage')
const CourseBuilderPage = page(studioPages, 'CourseBuilderPage')
const CreateCoursePage = page(studioPages, 'CreateCoursePage')
const CurriculumTab = page(studioPages, 'CurriculumTab')
const ImportTab = page(studioPages, 'ImportTab')
const OverviewTab = page(studioPages, 'OverviewTab')
const SettingsTab = page(studioPages, 'SettingsTab')
const StudioCourseList = page(studioPages, 'StudioCourseList')
const StudioPreviewRoute = page(studioPages, 'StudioPreviewRoute')

/** A lazily loaded screen, with the usual loading state while its chunk arrives, and a reload
 * offer if it can't be downloaded (e.g. an old tab after a deploy). */
function Lazy({ children }: { children: ReactNode }) {
  return (
    <LazyErrorBoundary>
      <Suspense fallback={<PageState kind="loading" />}>{children}</Suspense>
    </LazyErrorBoundary>
  )
}

/** Anyone holding one of these gets the console (and sees what they may open). */
const CONSOLE_ACTIONS = [
  CAN.viewResults,
  CAN.viewAudit,
  CAN.manageUsers,
  CAN.manageRoles,
  CAN.authorContent,
  CAN.publishCourse,
  CAN.rateSimulations,
  CAN.manageReviews,
  CAN.manageEnrollments,
  CAN.manageSessions,
]

function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<CourseListPage />} />
        <Route path="/progress" element={<ProgressPage />} />
        <Route path="/notifications" element={<NotificationsPage />} />
        <Route path="/certificates/:code" element={<CertificatePage />} />
        <Route path="/account/password" element={<ChangePasswordPage />} />
        {/* CourseRoute loads the tree once for both the landing and lesson views. */}
        <Route path="/courses/:courseId" element={<CourseRoute />}>
          <Route index element={<CourseLandingPage />} />
          <Route element={<CourseLayout />}>
            <Route path="lessons/:nodeId" element={<LessonPage />} />
          </Route>
        </Route>

        {/* Admin Console: whatever the server says this person may manage. */}
        <Route
          path="/admin"
          element={
            <RequireCapability any={CONSOLE_ACTIONS}>
              <Lazy>
                <AdminLayout />
              </Lazy>
            </RequireCapability>
          }
        >
          <Route
            index
            element={
              <Lazy>
                <AdminIndex />
              </Lazy>
            }
          />
          <Route
            path="results"
            element={
              <RequireCapability action={CAN.viewResults}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route index element={<Navigate to="dashboard" replace />} />
            <Route
              path="dashboard"
              element={
                <Lazy>
                  <DashboardPage />
                </Lazy>
              }
            />
            {/* The Dashboard replaced the old Learners list. */}
            <Route path="learners" element={<Navigate to="/admin/results/dashboard" replace />} />
            <Route
              path="learners/:userId"
              element={
                <Lazy>
                  <LearnerDetailPage />
                </Lazy>
              }
            />
            <Route
              path="quizzes"
              element={
                <Lazy>
                  <QuizzesPage />
                </Lazy>
              }
            />
            <Route
              path="quizzes/:activityId"
              element={
                <Lazy>
                  <QuizDetailPage />
                </Lazy>
              }
            />
            <Route
              path="sessions/:sessionId"
              element={
                <Lazy>
                  <SimTranscriptPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="courses"
            element={
              <RequireCapability any={[CAN.authorContent, CAN.publishCourse]}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <CoursesPage />
                </Lazy>
              }
            />
            <Route
              path=":courseId"
              element={
                <Lazy>
                  <CourseDetailPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="live"
            element={
              <RequireCapability action={CAN.manageSessions}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <LiveSessionsPage />
                </Lazy>
              }
            />
            <Route
              path=":sessionId"
              element={
                <Lazy>
                  <LiveSessionPage />
                </Lazy>
              }
            />
          </Route>
          <Route path="ratings">
            {/* A quiz's marking is also opened read-only from Results ("View breakdown"). */}
            <Route
              path="quiz/:reviewId"
              element={
                <RequireCapability any={[CAN.rateSimulations, CAN.manageReviews, CAN.viewResults]}>
                  <Lazy>
                    <QuizReviewPage />
                  </Lazy>
                </RequireCapability>
              }
            />
            <Route
              element={
                <RequireCapability any={[CAN.rateSimulations, CAN.manageReviews]}>
                  <Outlet />
                </RequireCapability>
              }
            >
              <Route
                index
                element={
                  <Lazy>
                    <RatingsPage />
                  </Lazy>
                }
              />
              <Route
                path=":submissionId"
                element={
                  <Lazy>
                    <RatingPage />
                  </Lazy>
                }
              />
            </Route>
          </Route>
          <Route
            path="practice"
            element={
              <RequireCapability any={[CAN.authorContent, CAN.publishCourse]}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <PracticeScenariosPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="enrollments"
            element={
              <RequireCapability action={CAN.manageEnrollments}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <EnrollmentsPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="programs"
            element={
              <RequireCapability action={CAN.manageEnrollments}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <ProgramsPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="users"
            element={
              <RequireCapability action={CAN.manageUsers}>
                <Outlet />
              </RequireCapability>
            }
          >
            <Route
              index
              element={
                <Lazy>
                  <UsersPage />
                </Lazy>
              }
            />
            <Route
              path=":userId"
              element={
                <Lazy>
                  <UserDetailPage />
                </Lazy>
              }
            />
          </Route>
          <Route
            path="signins"
            element={
              <RequireCapability action={CAN.manageUsers}>
                <Lazy>
                  <SignInsPage />
                </Lazy>
              </RequireCapability>
            }
          />
          <Route
            path="roles"
            element={
              <RequireCapability action={CAN.manageRoles}>
                <Lazy>
                  <RolesPage />
                </Lazy>
              </RequireCapability>
            }
          />
          <Route
            path="audit"
            element={
              <RequireCapability action={CAN.viewAudit}>
                <Lazy>
                  <AuditPage />
                </Lazy>
              </RequireCapability>
            }
          />
        </Route>

        {/* Studio: authoring for anyone the server says may author content. */}
        <Route
          path="/studio"
          element={
            <RequireCapability action={CAN.authorContent}>
              <Outlet />
            </RequireCapability>
          }
        >
          <Route
            index
            element={
              <Lazy>
                <StudioCourseList />
              </Lazy>
            }
          />
          <Route
            path="new"
            element={
              <Lazy>
                <CreateCoursePage />
              </Lazy>
            }
          />
          <Route
            path="courses/:courseId"
            element={
              <Lazy>
                <CourseBuilderPage />
              </Lazy>
            }
          >
            <Route index element={<Navigate to="curriculum" replace />} />
            <Route
              path="overview"
              element={
                <Lazy>
                  <OverviewTab />
                </Lazy>
              }
            />
            <Route
              path="curriculum"
              element={
                <Lazy>
                  <CurriculumTab />
                </Lazy>
              }
            />
            <Route
              path="curriculum/:nodeId"
              element={
                <Lazy>
                  <CurriculumTab />
                </Lazy>
              }
            />
            <Route
              path="import"
              element={
                <Lazy>
                  <ImportTab />
                </Lazy>
              }
            />
            <Route
              path="settings"
              element={
                <Lazy>
                  <SettingsTab />
                </Lazy>
              }
            />
          </Route>
          {/* The learner screens, fed with the draft. */}
          <Route
            path="courses/:courseId/preview"
            element={
              <Lazy>
                <StudioPreviewRoute />
              </Lazy>
            }
          >
            <Route index element={<CourseLandingPage />} />
            <Route element={<CourseLayout />}>
              <Route path="lessons/:nodeId" element={<LessonPage />} />
            </Route>
          </Route>
        </Route>

        {/* Anything else: say so, instead of leaving the page blank. */}
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}

function NotFound() {
  return (
    <PageState kind="empty" title="We can’t find that page">
      It may have moved, or the link may be wrong. <Link to="/">Back to My courses</Link>
    </PageState>
  )
}

export default App
