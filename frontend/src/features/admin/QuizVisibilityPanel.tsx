import { useState } from "react";

import { formatWhen } from "../catalog/activities/quizSchedule";
import { ConfirmDialog } from "../studio/ConfirmDialog";
import {
  adminApi,
  type QuizLearnerRow,
  type QuizVisibility,
  type QuizVisibilityMode,
} from "./adminApi";
import styles from "./QuizSettings.module.css";

interface Props {
  quizId: number;
  visibility: QuizVisibility;
  learners: QuizLearnerRow[];
  /** May change it (the server checks too); without it the setting is only described. */
  canEdit: boolean;
  onDone: () => void;
}

const plural = (n: number, one: string, many: string) =>
  `${n} ${n === 1 ? one : many}`;

/** Choices for "show it to learners": at opening time, or this many hours before. */
const EARLY_HOURS = [0, 1, 2, 3, 6, 12, 24, 48, 72];

/** What learners see now, in one sentence. */
function describeVisibility(v: QuizVisibility): string {
  if (v.mode === "manual") {
    return "Hidden from learners. Those who already attempted it still see it and their results, but can’t start a new attempt.";
  }
  if (v.mode === "until_open") {
    if (!v.shown_from) {
      return "Hidden from learners until it has an opening time. Anyone who has opened it keeps seeing it.";
    }
    const when = formatWhen(Date.parse(v.shown_from));
    const early =
      v.show_hours_before > 0
        ? ` (${plural(v.show_hours_before, "hour", "hours")} before it opens)`
        : "";
    return Date.parse(v.shown_from) > Date.now()
      ? `Hidden from learners until ${when}${early}. Anyone who has opened it keeps seeing it.`
      : `Shown to learners since ${when}${early}.`;
  }
  return "Shown to learners.";
}

/** The state in two or three words, for the pill beside the title. */
function stateOf(v: QuizVisibility): { label: string; tone: string } {
  if (v.mode === "manual") return { label: "Hidden", tone: styles.pillHeld };
  if (v.mode === "until_open") {
    const hidden = !v.shown_from || Date.parse(v.shown_from) > Date.now();
    return hidden
      ? { label: "Hidden until it opens", tone: styles.pillHeld }
      : { label: "Shown", tone: styles.pillOk };
  }
  return { label: "Shown", tone: styles.pillOk };
}

/** Who sees the quiz: shown, hidden until it opens (a surprise test), or hidden until an admin
 * shows it again. Applies to every version of the course at once. */
export function QuizVisibilityPanel({
  quizId,
  visibility,
  learners,
  canEdit,
  onDone,
}: Props) {
  const [mode, setMode] = useState<QuizVisibilityMode>(visibility.mode);
  const [early, setEarly] = useState(visibility.show_hours_before);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const changed =
    mode !== visibility.mode ||
    (mode === "until_open" && early !== visibility.show_hours_before);
  const running = learners.filter((l) => l.run && !l.run.paused_at).length;
  const earlyChoices = EARLY_HOURS.includes(early)
    ? EARLY_HOURS
    : [...EARLY_HOURS, early].sort((a, b) => a - b);

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      await adminApi.setQuizVisibility(quizId, {
        mode,
        show_hours_before: mode === "until_open" ? early : 0,
      });
      setDone("Saved. It applies to every learner now.");
      setConfirming(false);
      onDone();
    } catch (err) {
      setProblem(
        err instanceof Error
          ? err.message
          : "That didn’t save. Please try again.",
      );
      setConfirming(false);
    } finally {
      setBusy(false);
    }
  }

  function submit() {
    setDone(null);
    // Hiding it pauses attempts under way: say so first.
    if (mode === "manual" && visibility.mode !== "manual" && running > 0) {
      setConfirming(true);
      return;
    }
    void save();
  }

  return (
    <section className={styles.panel} aria-labelledby={`visibility-${quizId}`}>
      <div className={styles.head}>
        <h2 id={`visibility-${quizId}`} className={styles.title}>
          Visibility
        </h2>
        <span className={`${styles.pill} ${stateOf(visibility).tone}`}>
          {stateOf(visibility).label}
        </span>
        {canEdit && (
          <button
            type="button"
            className={`btn btn-primary btn-sm ${styles.headAction}`}
            disabled={!changed || busy}
            onClick={submit}
          >
            Save
          </button>
        )}
      </div>
      <p className={styles.lead}>{describeVisibility(visibility)}</p>
      {canEdit && (
        <>
          <fieldset className={styles.options}>
            <legend className="sr-only">Who sees this quiz</legend>
            <label className={styles.option}>
              <input
                type="radio"
                name={`visibility-${quizId}`}
                checked={mode === "shown"}
                onChange={() => setMode("shown")}
              />
              Show to learners
            </label>
            <label className={styles.option}>
              <input
                type="radio"
                name={`visibility-${quizId}`}
                checked={mode === "until_open"}
                disabled={
                  !visibility.has_opening_time &&
                  visibility.mode !== "until_open"
                }
                onChange={() => setMode("until_open")}
              />
              Hide until it opens
            </label>
            {!visibility.has_opening_time &&
              visibility.mode !== "until_open" && (
                <p className={styles.hint}>
                  Needs an opening time. Set one in the exam schedule first.
                </p>
              )}
            <label className={styles.option}>
              <input
                type="radio"
                name={`visibility-${quizId}`}
                checked={mode === "manual"}
                onChange={() => setMode("manual")}
              />
              Hide until I show it
            </label>
            {mode === "manual" && (
              <p className={styles.hint}>
                Learners who haven’t attempted it see no sign of it. Lessons
                after it stay locked, and it still counts toward the course.
              </p>
            )}
          </fieldset>
          {mode === "until_open" && (
            <div className={styles.field}>
              <label htmlFor={`visibility-early-${quizId}`}>
                Show it to learners
              </label>
              <select
                id={`visibility-early-${quizId}`}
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
            </div>
          )}
        </>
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
      {confirming && (
        <ConfirmDialog
          title="Hide this quiz?"
          confirmLabel="Hide it"
          busy={busy}
          onConfirm={() => void save()}
          onCancel={() => setConfirming(false)}
        >
          {plural(running, "learner is", "learners are")} taking it now. Their
          attempts are paused and carry on, with the time they had left, when
          you show it again.
        </ConfirmDialog>
      )}
    </section>
  );
}
