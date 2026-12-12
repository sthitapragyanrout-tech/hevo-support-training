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
import styles from "./QuizSettings.module.css";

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

function Fact({
  label,
  when,
  unset,
}: {
  label: string;
  when: string | null;
  unset: string;
}) {
  return (
    <div className={styles.fact}>
      <dt>{label}</dt>
      <dd>
        {when ? (
          formatWhen(Date.parse(when))
        ) : (
          <span className={styles.unset}>{unset}</span>
        )}
      </dd>
    </div>
  );
}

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
      <div className={styles.head}>
        <h2 id={`schedule-${quizId}`} className={styles.title}>
          Exam schedule
        </h2>
        <span
          className={`${styles.pill} ${schedule.set_here ? styles.pillInfo : ""}`}
        >
          {schedule.set_here ? "Set here" : "From the course"}
        </span>
      </div>
      <dl className={styles.facts}>
        <Fact label="Opens" when={schedule.opens_at} unset="Open now" />
        <Fact
          label="Closes"
          when={schedule.closes_at}
          unset="No closing time"
        />
        <div className={styles.fact}>
          <dt>Time limit</dt>
          <dd>
            {schedule.time_limit_minutes ? (
              `${schedule.time_limit_minutes} min each`
            ) : (
              <span className={styles.unset}>No time limit</span>
            )}
          </dd>
        </div>
      </dl>
      <p className={styles.sub}>
        {schedule.set_here
          ? "Set here. It applies to every learner on every version of the course; the times in the course settings aren’t used."
          : "From the course settings. Change it here to move it for everyone without publishing the course."}
      </p>
      {canEdit && (
        <div className={`${styles.actions} ${styles.actionsNear}`}>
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
      {done && (
        <p role="status" className={styles.status}>
          {done}
        </p>
      )}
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
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [openedAt] = useState(() => Date.now());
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
    if (!opensIso && !closesIso && minutes === null) {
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
