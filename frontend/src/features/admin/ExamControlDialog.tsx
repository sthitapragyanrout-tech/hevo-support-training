import { useState } from "react";

import { Dialog } from "../../components/Dialog";
import { adminApi } from "./adminApi";
import styles from "./ExamActionDialog.module.css";

export type ExamControl = "pause" | "resume" | "resetTime" | "stop";

interface Props {
  kind: ExamControl;
  learnerId: number;
  learnerName: string;
  quizId: number;
  /** The quiz's time limit in minutes (for Reset time). */
  timeLimit: number | null;
  onDone: (message: string) => void;
  onClose: () => void;
}

/** Pause, resume, reset the time of, or stop one learner's attempt in progress. Each says exactly
 * what will happen and is recorded in the audit log. Their screen follows within a few seconds. */
export function ExamControlDialog({
  kind,
  learnerId,
  learnerName,
  quizId,
  timeLimit,
  onDone,
  onClose,
}: Props) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function run(action: () => Promise<string>) {
    setProblem(null);
    setBusy(true);
    try {
      onDone(await action());
    } catch (err) {
      setProblem(
        err instanceof Error
          ? err.message
          : "That didn’t work. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  const pause = () =>
    run(async () => {
      await adminApi.pauseQuiz(learnerId, quizId);
      return `Paused ${learnerName}’s attempt.`;
    });
  const resume = () =>
    run(async () => {
      await adminApi.resumeQuiz(learnerId, quizId);
      return `Resumed ${learnerName}’s attempt. The time it was paused was given back.`;
    });
  const resetTime = () =>
    run(async () => {
      await adminApi.resetQuizTime(learnerId, quizId);
      return `${learnerName} has the full ${timeLimit} minutes again.`;
    });
  const end = () =>
    run(async () => {
      await adminApi.endQuiz(learnerId, quizId);
      return `Ended ${learnerName}’s attempt and submitted their saved answers.`;
    });
  const withdraw = () =>
    run(async () => {
      await adminApi.withdrawQuiz(learnerId, quizId);
      return `Withdrew ${learnerName}’s attempt. It doesn’t count as a try.`;
    });

  const cancel = (
    <button type="button" className="btn btn-ghost" onClick={onClose}>
      Cancel
    </button>
  );
  const button = (label: string, onClick: () => void, primary = true) => (
    <button
      type="button"
      className={`btn ${primary ? "btn-primary" : ""}`}
      disabled={busy}
      onClick={onClick}
    >
      {label}
    </button>
  );
  const problemLine = problem && (
    <p role="alert" className={styles.problem}>
      {problem}
    </p>
  );
  const follows = "Their screen follows within a few seconds.";

  if (kind === "stop") {
    return (
      <Dialog
        title={`Stop ${learnerName}’s attempt`}
        role="alertdialog"
        width={520}
        onClose={onClose}
        actions={
          <>
            {cancel}
            {button("Withdraw", () => void withdraw(), false)}
            {button("End and submit", () => void end())}
          </>
        }
      >
        <p className={styles.hint}>
          <strong>End and submit:</strong> the answers they have saved are
          submitted and marked like any other attempt. Anything typed in the
          last few seconds may not have been saved yet.
        </p>
        <p className={styles.hint}>
          <strong>Withdraw:</strong> the attempt is thrown away. Nothing is
          scored and it doesn’t count as a try. They can start again only while
          the quiz is open, or if you let them.
        </p>
        <p className={styles.hint}>{follows}</p>
        {problemLine}
      </Dialog>
    );
  }

  const text = {
    pause: {
      title: `Pause ${learnerName}’s attempt?`,
      body: `Their clock stops and the questions are hidden until you resume. Their answers so far are kept. ${follows}`,
      label: "Pause",
      act: pause,
    },
    resume: {
      title: `Resume ${learnerName}’s attempt?`,
      body: `Their clock restarts with the time they had left when it was paused. ${follows}`,
      label: "Resume",
      act: resume,
    },
    resetTime: {
      title: `Reset ${learnerName}’s time?`,
      body: `They get the full ${timeLimit} minutes again, counted from now (or from the pause, if it is paused), even past the closing time. Their answers are kept. ${follows}`,
      label: "Reset time",
      act: resetTime,
    },
  }[kind];

  return (
    <Dialog
      title={text.title}
      role="alertdialog"
      onClose={onClose}
      actions={
        <>
          {cancel}
          {button(text.label, () => void text.act())}
        </>
      }
    >
      <p className={styles.hint}>{text.body}</p>
      {problemLine}
    </Dialog>
  );
}
