import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderAt } from "./testHelpers";

const VIEW = "progress.view_results";
const MANAGE = "progress.manage_exams";
const URL = "/api/v1/admin/results/quizzes/6/";
const action = (learner: number, name: string) =>
  `/api/v1/admin/results/learners/${learner}/activities/6/${name}/`;

afterEach(() => vi.unstubAllGlobals());

const TIMES = {
  opens_at: "2026-12-12T04:30:00Z",
  closes_at: "2026-12-12T06:00:00Z",
  time_limit_minutes: 60 as number | null,
};

function row(id: number, name: string, extra: Record<string, unknown>) {
  return {
    user_id: id,
    name,
    email: `${name.split(" ")[0].toLowerCase()}@example.com`,
    state: "started",
    attempts: 0,
    best_score: null,
    last_score: null,
    last_attempt_at: null,
    release_status: "in_progress",
    run: null,
    ...extra,
  };
}

const RUN = {
  in_progress: true,
  started_at: "2026-12-12T04:35:00Z",
  deadline: "2026-12-12T05:35:00Z",
  saved_at: null,
  unlocked_until: null,
  paused_at: null,
  last_end: null,
};

function quiz(learners: unknown[], limit: number | null = 60) {
  const times = { ...TIMES, time_limit_minutes: limit };
  return {
    id: 6,
    title: "DBMS Set A",
    course: "Intern Training",
    version: 1,
    lesson: "Assessment",
    max_attempts: 1,
    learners,
    release: {
      held: true,
      ready: 0,
      published: 0,
      awaiting_marks: 0,
      in_progress: [],
      closes_at: TIMES.closes_at,
      review_open: false,
      can_publish: false,
      blocking: "x",
    },
    schedule: { ...times, set_here: false, course: times, updated_at: null },
  };
}

const BOB = row(12, "Bob B", { run: RUN });
const PAUSED = row(14, "Pat P", {
  run: { ...RUN, paused_at: "2026-12-12T05:00:00Z" },
});
const CY = row(13, "Cy C", {
  state: "not_started",
  release_status: "not_started",
});

const learnerRow = (name: string) =>
  screen.getByRole("link", { name: new RegExp(name) }).closest("tr")!;

describe("Live control of an attempt", () => {
  it("offers pause, reset time and stop only to someone taking it", async () => {
    mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([BOB, PAUSED, CY]) },
    });
    renderAt("/admin/results/quizzes/6");
    await screen.findByRole("region", { name: "Results" });
    const bob = within(learnerRow("Bob B"));
    for (const label of ["Add time…", "Pause…", "Reset time…", "Stop…"]) {
      expect(bob.getByRole("button", { name: label })).toBeInTheDocument();
    }
    expect(bob.queryByRole("button", { name: "Resume…" })).toBeNull();
    expect(learnerRow("Pat P")).toHaveTextContent(/Paused since/);
    const pat = within(learnerRow("Pat P"));
    expect(pat.getByRole("button", { name: "Resume…" })).toBeInTheDocument();
    expect(pat.queryByRole("button", { name: "Pause…" })).toBeNull();
    expect(pat.getByRole("button", { name: "Stop…" })).toBeInTheDocument();
    const cy = within(learnerRow("Cy C"));
    expect(
      cy.queryByRole("button", { name: /Pause|Stop|Reset time/ }),
    ).toBeNull();
  });

  it("has no Reset time without a time limit", async () => {
    mockApi([VIEW, MANAGE], { [`GET ${URL}`]: { body: quiz([BOB], null) } });
    renderAt("/admin/results/quizzes/6");
    await screen.findByRole("region", { name: "Results" });
    expect(
      within(learnerRow("Bob B")).queryByRole("button", {
        name: "Reset time…",
      }),
    ).toBeNull();
  });

  it("pauses after confirming, and says what happens", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([BOB]) },
      [`POST ${action(12, "pause")}`]: { body: { paused_at: "x" } },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(await screen.findByRole("button", { name: "Pause…" }));
    const dialog = screen.getByRole("alertdialog", {
      name: "Pause Bob B’s attempt?",
    });
    expect(dialog).toHaveTextContent(
      "Their clock stops and the questions are hidden",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause" }));
    expect(
      await screen.findByText("Paused Bob B’s attempt."),
    ).toBeInTheDocument();
    expect(calls).toContainEqual(
      expect.objectContaining({ method: "POST", path: action(12, "pause") }),
    );
  });

  it("resumes a paused attempt", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([PAUSED]) },
      [`POST ${action(14, "resume")}`]: { body: { paused_seconds: 300 } },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(await screen.findByRole("button", { name: "Resume…" }));
    const dialog = screen.getByRole("alertdialog", {
      name: "Resume Pat P’s attempt?",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Resume" }));
    expect(
      await screen.findByText(/Resumed Pat P’s attempt/),
    ).toBeInTheDocument();
    expect(calls).toContainEqual(
      expect.objectContaining({ path: action(14, "resume") }),
    );
  });

  it("resets the time to the full limit", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([BOB]) },
      [`POST ${action(12, "reset-time")}`]: { body: { deadline: [null, "x"] } },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(await screen.findByRole("button", { name: "Reset time…" }));
    const dialog = screen.getByRole("alertdialog", {
      name: "Reset Bob B’s time?",
    });
    expect(dialog).toHaveTextContent("They get the full 60 minutes again");
    fireEvent.click(within(dialog).getByRole("button", { name: "Reset time" }));
    expect(
      await screen.findByText("Bob B has the full 60 minutes again."),
    ).toBeInTheDocument();
    expect(calls).toContainEqual(
      expect.objectContaining({ path: action(12, "reset-time") }),
    );
  });

  it("stops by ending and submitting, or by withdrawing", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([BOB]) },
      [`POST ${action(12, "end")}`]: { body: { answered: 3 } },
      [`POST ${action(12, "withdraw")}`]: { body: { answers_discarded: 3 } },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(await screen.findByRole("button", { name: "Stop…" }));
    let dialog = screen.getByRole("alertdialog", {
      name: "Stop Bob B’s attempt",
    });
    expect(dialog).toHaveTextContent(
      "Anything typed in the last few seconds may not have been saved",
    );
    expect(dialog).toHaveTextContent("it doesn’t count as a try");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "End and submit" }),
    );
    expect(
      await screen.findByText(
        "Ended Bob B’s attempt and submitted their saved answers.",
      ),
    ).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Stop…" }));
    dialog = screen.getByRole("alertdialog", { name: "Stop Bob B’s attempt" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Withdraw" }));
    expect(
      await screen.findByText(
        "Withdrew Bob B’s attempt. It doesn’t count as a try.",
      ),
    ).toBeInTheDocument();
    const posted = calls.filter((c) => c.method === "POST").map((c) => c.path);
    expect(posted).toEqual([action(12, "end"), action(12, "withdraw")]);
  });

  it("shows the refusal when someone else acted first", async () => {
    mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz([BOB]) },
      [`POST ${action(12, "pause")}`]: {
        status: 409,
        body: { detail: "Their attempt is already paused." },
      },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(await screen.findByRole("button", { name: "Pause…" }));
    const dialog = screen.getByRole("alertdialog", {
      name: "Pause Bob B’s attempt?",
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Pause" }));
    await waitFor(() =>
      expect(within(dialog).getByRole("alert")).toHaveTextContent(
        "already paused",
      ),
    );
  });

  it("says how a finished attempt ended when an admin ended or withdrew it", async () => {
    const ended = row(15, "Eve E", {
      state: "completed",
      attempts: 1,
      release_status: "ready",
      run: {
        ...RUN,
        in_progress: false,
        deadline: null,
        last_end: { how: "ended", at: "2026-12-12T05:10:00Z" },
      },
    });
    const gone = row(16, "Wes W", {
      state: "started",
      release_status: "not_started",
      run: {
        ...RUN,
        in_progress: false,
        deadline: null,
        last_end: { how: "withdrawn", at: "2026-12-12T05:10:00Z" },
      },
    });
    mockApi([VIEW, MANAGE], { [`GET ${URL}`]: { body: quiz([ended, gone]) } });
    renderAt("/admin/results/quizzes/6");
    await screen.findByRole("region", { name: "Results" });
    expect(learnerRow("Eve E")).toHaveTextContent(
      "Marked · results not published yet · ended by an administrator",
    );
    expect(learnerRow("Wes W")).toHaveTextContent(
      /Not started · attempt withdrawn/,
    );
    expect(
      within(learnerRow("Wes W")).getByRole("button", {
        name: "Let them start…",
      }),
    ).toBeInTheDocument();
  });

  it("shows none of it to someone who can’t run exams", async () => {
    mockApi([VIEW], { [`GET ${URL}`]: { body: quiz([BOB, PAUSED]) } });
    renderAt("/admin/results/quizzes/6");
    await screen.findByRole("region", { name: "Results" });
    expect(
      screen.queryByRole("button", { name: /Pause|Resume|Stop|Reset time/ }),
    ).toBeNull();
    expect(learnerRow("Pat P")).toHaveTextContent(/Paused since/);
  });
});
