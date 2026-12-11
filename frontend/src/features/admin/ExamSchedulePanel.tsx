import { useState } from "react";

import { Dialog } from "../../components/Dialog";
import { fromLocalInput, toLocalInput } from "../../lib/dateInput";
import { formatWhen } from "../catalog/activities/quizSchedule";
import { ConfirmDialog } from "../studio/ConfirmDialog";
import {
  adminApi,
  type QuizExamSchedule,
  type QuizLearnerRow,
  type QuizRelease,
} from "./adminApi";
import dialogStyles from "./ExamActionDialog.module.css";
import styles from "./ReleasePanel.module.css";

interface Props {
  quizId: number;
  schedule: QuizExamSchedule;
  release: QuizRelease;
  learners: QuizLearnerRow[];
  /** May change it (the server checks too); without it only the times are shown. */
  canEdit: boolean;
  onDone: () => void;
}

const plural = (n: number, one: string, many: string) =>
  `${n} ${n === 1 ? one : many}`;

type Times = Pick<
  QuizExamSchedule,
  "opens_at" | "closes_at" | "time_limit_minutes"
>;

/** "Opens 12 Dec, 10:00 IST · closes 12 Dec, 11:30 IST · 60 min", or what is missing. */
function describeTimes(t: Times): string {
  const parts = [
    t.opens_at ? `Opens ${formatWhen(Date.parse(t.opens_at))}` : "Open now",
    t.closes_at
      ? `closes ${formatWhen(Date.parse(t.closes_at))}`
      : "no closing time",
    t.time_limit_minutes ? `${t.time_limit_minutes} min each` : "no time limit",
  ];
  return parts.join(" · ");
}

/** "Hidden from learners until 12 Dec, 08:00 IST (2 hours before it opens)", or null. */
function describeHiding(s: QuizExamSchedule): string | null {
  if (!s.hidden_until_open) return null;
  if (!s.shown_from) {
    return "Hidden from learners until you set an opening time. What comes after it stays locked.";
  }
  const when = formatWhen(Date.parse(s.shown_from));
  const hours = s.show_hours_before ?? 0;
  const early =
    hours > 0 ? ` (${plural(hours, "hour", "hours")} before it opens)` : "";
  return Date.parse(s.shown_from) > Date.now()
    ? `Hidden from learners until ${when}${early}.`
    : `Shown to learners since ${when}${early}.`;
}

/** Choices for "show it to learners": at opening time, or this many hours before. */
const EARLY_HOURS = [0, 1, 2, 3, 6, 12, 24, 48, 72];

function zoneName(): string {
  const part = new Intl.DateTimeFormat(undefined, { timeZoneName: "short" })
    .formatToParts(new Date())
    .find((p) => p.type === "timeZoneName");
  return part?.value ?? "local time";
}

/** Learners who can look back at their answers now and would lose that if the quiz closed later
 * (finished, results not published). Published results are never hidden again. */
function reviewing(release: QuizRelease, learners: QuizLearnerRow[]): number {
  if (!release.review_open) return 0;
  return learners.filter(
    (l) =>
      l.release_status === "ready" || l.release_status === "awaiting_marks",
  ).length;
}

/** A scheduled quiz's opening time, closing time and time limit, changed here rather than in the
 * course: it applies at once to every learner, with no publishing. */
export function ExamSchedulePanel({
  quizId,
  schedule,
  release,
  learners,
  canEdit,
  onDone,
}: Props) {
  const [editing, setEditing] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function clear() {
    setBusy(true);
    setProblem(null);
    try {
      await adminApi.clearQuizSchedule(quizId);
      setDone("Back to the course’s times.");
      setClearing(false);
      onDone();
    } catch (err) {
      setProblem(
        err instanceof Error
          ? err.message
          : "That didn’t work. Please try again.",
      );
      setClearing(false);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={styles.panel} aria-labelledby={`schedule-${quizId}`}>
      <h2 id={`schedule-${quizId}`} className={styles.title}>
        Exam schedule
      </h2>
      <p>{describeTimes(schedule)}</p>
      {describeHiding(schedule) && <p>{describeHiding(schedule)}</p>}
      <p className={styles.sub}>
        {schedule.set_here
          ? "Set here. It applies to every learner on every version of the course; the times in the course settings aren’t used."
          : "From the course settings. Change it here to move it for everyone without publishing the course."}
      </p>
      {canEdit && (
        <div className={styles.actions}>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setDone(null);
              setEditing(true);
            }}
          >
            Change times…
          </button>
          {schedule.set_here && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                setDone(null);
                setClearing(true);
              }}
            >
              Use the course’s times
            </button>
          )}
        </div>
      )}
      {problem && (
        <p role="alert" className={styles.problem}>
          {problem}
        </p>
      )}
      {done && <p role="status">{done}</p>}
      {editing && (
        <ScheduleDialog
          quizId={quizId}
          schedule={schedule}
          reviewing={reviewing(release, learners)}
          onClose={() => setEditing(false)}
          onDone={() => {
            setEditing(false);
            setDone("Saved. It applies from now.");
            onDone();
          }}
        />
      )}
      {clearing && (
        <ConfirmDialog
          title="Use the course’s times?"
          confirmLabel="Use the course’s times"
          busy={busy}
          onConfirm={() => void clear()}
          onCancel={() => setClearing(false)}
        >
          The quiz goes back to {describeTimes(schedule.course)}. Attempts
          already under way keep their end time.
        </ConfirmDialog>
      )}
    </section>
  );
}

interface DialogProps {
  quizId: number;
  schedule: QuizExamSchedule;
  /** Learners who can look back at their answers now (see `reviewing`). */
  reviewing: number;
  onClose: () => void;
  onDone: () => void;
}

function ScheduleDialog({
  quizId,
  schedule,
  reviewing,
  onClose,
  onDone,
}: DialogProps) {
  const [opens, setOpens] = useState(() => toLocalInput(schedule.opens_at));
  const [closes, setCloses] = useState(() => toLocalInput(schedule.closes_at));
  const [limit, setLimit] = useState(() =>
    schedule.time_limit_minutes ? String(schedule.time_limit_minutes) : "",
  );
  const [hidden, setHidden] = useState(() => !!schedule.hidden_until_open);
  const [early, setEarly] = useState(() => schedule.show_hours_before ?? 0);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [openedAt] = useState(() => Date.now());
  const earlyChoices = EARLY_HOURS.includes(early)
    ? EARLY_HOURS
    : [...EARLY_HOURS, early].sort((a, b) => a - b);
  const zone = zoneName();

  const closesIso = fromLocalInput(closes);
  // Moving the close later (or removing it) hides the look-back again until it passes.
  // Compared to the minute: that is all the field shows.
  const minute = (iso: string | null) =>
    iso ? Math.floor(Date.parse(iso) / 60000) * 60000 : null;
  const current = minute(schedule.closes_at);
  const next = minute(closesIso);
  const hidesReview =
    reviewing > 0 && next !== current && (next === null || next > openedAt);

  async function save() {
    setProblem(null);
    const opensIso = fromLocalInput(opens);
    const text = limit.trim();
    const minutes = text === "" ? null : Number(text);
    if (
      minutes !== null &&
      (!Number.isInteger(minutes) || minutes < 1 || minutes > 600)
    ) {
      setProblem(
        "Enter whole minutes from 1 to 600, or leave it empty for no limit.",
      );
      return;
    }
    if (
      opensIso &&
      closesIso &&
      Date.parse(closesIso) <= Date.parse(opensIso)
    ) {
      setProblem("The closing time must be after the opening time.");
      return;
    }
    if (!opensIso && !closesIso && minutes === null && !hidden) {
      setProblem(
        "Set an opening time, a closing time or a time limit. To go back to the course’s times, use that button instead.",
      );
      return;
    }
    setBusy(true);
    try {
      await adminApi.saveQuizSchedule(quizId, {
        opens_at: opensIso,
        closes_at: closesIso,
        time_limit_minutes: minutes,
        hidden_until_open: hidden,
        show_hours_before: hidden ? early : 0,
      });
      onDone();
    } catch (err) {
      setProblem(
        err instanceof Error
          ? err.message
          : "That didn’t save. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog
      title="Change the exam schedule"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void save()}
          >
            Save
          </button>
        </>
      }
    >
      <div className={dialogStyles.field}>
        <label htmlFor={`sched-opens-${quizId}`}>Opens at</label>
        <input
          id={`sched-opens-${quizId}`}
          className="input"
          type="datetime-local"
          value={opens}
          onChange={(e) => setOpens(e.target.value)}
        />
      </div>
      <div className={dialogStyles.field}>
        <label htmlFor={`sched-closes-${quizId}`}>Closes at</label>
        <input
          id={`sched-closes-${quizId}`}
          className="input"
          type="datetime-local"
          value={closes}
          onChange={(e) => setCloses(e.target.value)}
        />
      </div>
      <div className={dialogStyles.field}>
        <label htmlFor={`sched-limit-${quizId}`}>Time limit (minutes)</label>
        <input
          id={`sched-limit-${quizId}`}
          className="input"
          type="number"
          min={1}
          max={600}
          value={limit}
          onChange={(e) => setLimit(e.target.value)}
        />
        <p className={dialogStyles.hint}>
          Times are in {zone}. Leave a field empty for none. It applies to
          everyone who starts from now on; attempts already under way keep their
          end time. Published results stay published.
        </p>
      </div>
      <div className={dialogStyles.field}>
        <label>
          <input
            type="checkbox"
            checked={hidden}
            onChange={(e) => setHidden(e.target.checked)}
          />{" "}
          Hide from learners until it opens
        </label>
        <p className={dialogStyles.hint}>
          Learners see no sign of it: not in the course, not in their progress.
          Lessons after it stay locked and say only that they open after the
          work before them. Anyone who has started it keeps seeing it. With no
          opening time it stays hidden until you set one.
        </p>
      </div>
      {hidden && (
        <div className={dialogStyles.field}>
          <label htmlFor={`sched-early-${quizId}`}>Show it to learners</label>
          <select
            id={`sched-early-${quizId}`}
            className="input"
            value={early}
            onChange={(e) => setEarly(Number(e.target.value))}
          >
            {earlyChoices.map((h) => (
              <option key={h} value={h}>
                {h === 0
                  ? "When it opens"
                  : `${plural(h, "hour", "hours")} before it opens`}
              </option>
            ))}
          </select>
          {early > 0 && (
            <p className={dialogStyles.hint}>
              They can see it coming but can’t start it before it opens.
            </p>
          )}
        </div>
      )}
      {hidesReview && (
        <p role="note" className={dialogStyles.hint}>
          {plural(reviewing, "learner can", "learners can")} look back at their
          answers now. With this closing time, that is hidden again until the
          quiz closes.
        </p>
      )}
      {problem && (
        <p role="alert" className={dialogStyles.problem}>
          {problem}
        </p>
      )}
    </Dialog>
  );
}
