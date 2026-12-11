import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { mockApi, renderAt } from "./testHelpers";

const VIEW = "progress.view_results";
const MANAGE = "progress.manage_exams";
const URL = "/api/v1/admin/results/quizzes/6/";

afterEach(() => vi.unstubAllGlobals());

const COURSE_TIMES = {
  opens_at: "2026-12-12T04:30:00Z",
  closes_at: "2026-12-12T06:00:00Z",
  time_limit_minutes: 60,
};

function quiz(
  schedule: Record<string, unknown> = {},
  release: Record<string, unknown> = {},
) {
  return {
    id: 6,
    title: "DBMS Set A",
    course: "Intern Training",
    version: 1,
    lesson: "Assessment",
    max_attempts: 1,
    learners: [
      {
        user_id: 11,
        name: "Ann Ames",
        email: "ann@example.com",
        state: "completed",
        attempts: 1,
        best_score: 0.8,
        last_score: 0.8,
        last_attempt_at: "2026-12-12T05:00:00Z",
        release_status: "ready",
        run: null,
      },
      {
        user_id: 13,
        name: "Cy C",
        email: "cy@example.com",
        state: "not_started",
        attempts: 0,
        best_score: null,
        last_score: null,
        last_attempt_at: null,
        release_status: "not_started",
        run: null,
      },
    ],
    release: {
      held: true,
      ready: 1,
      published: 0,
      awaiting_marks: 0,
      in_progress: [],
      closes_at: COURSE_TIMES.closes_at,
      review_open: false,
      can_publish: true,
      blocking: null,
      ...release,
    },
    schedule: {
      ...COURSE_TIMES,
      set_here: false,
      course: COURSE_TIMES,
      updated_at: null,
      ...schedule,
    },
  };
}

const panel = () => screen.findByRole("region", { name: "Exam schedule" });

describe("Exam schedule", () => {
  it("shows the times and where they come from", async () => {
    mockApi([VIEW, MANAGE], { [`GET ${URL}`]: { body: quiz() } });
    renderAt("/admin/results/quizzes/6");
    const region = await panel();
    expect(region).toHaveTextContent(/Opens .* · closes .* · 60 min each/);
    expect(region).toHaveTextContent("From the course settings.");
    expect(
      within(region).queryByRole("button", { name: "Use the course’s times" }),
    ).toBeNull();
    expect(document.body.textContent).not.toMatch(
      /opens_at|set_here|time_limit/,
    );
  });

  it("saves new times for everyone, as moments in time", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz() },
      [`PUT ${URL}schedule/`]: {
        body: { schedule: quiz({ set_here: true }).schedule },
      },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(
      within(await panel()).getByRole("button", { name: "Change times…" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Change the exam schedule",
    });
    fireEvent.change(within(dialog).getByLabelText("Opens at"), {
      target: { value: "2026-12-20T10:00" },
    });
    fireEvent.change(within(dialog).getByLabelText("Closes at"), {
      target: { value: "" },
    });
    fireEvent.change(within(dialog).getByLabelText("Time limit (minutes)"), {
      target: { value: "45" },
    });
    expect(dialog).toHaveTextContent(
      "attempts already under way keep their end time",
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText("Saved. It applies from now."),
    ).toBeInTheDocument();
    expect(calls).toContainEqual(
      expect.objectContaining({
        method: "PUT",
        path: `${URL}schedule/`,
        body: {
          opens_at: new Date("2026-12-20T10:00").toISOString(),
          closes_at: null,
          time_limit_minutes: 45,
          hidden_until_open: false,
          show_hours_before: 0,
        },
      }),
    );
  });

  it("refuses an empty schedule or a closing time before the opening, without saving", async () => {
    const calls = mockApi([VIEW, MANAGE], { [`GET ${URL}`]: { body: quiz() } });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(
      within(await panel()).getByRole("button", { name: "Change times…" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Change the exam schedule",
    });
    fireEvent.change(within(dialog).getByLabelText("Opens at"), {
      target: { value: "2026-12-20T10:00" },
    });
    fireEvent.change(within(dialog).getByLabelText("Closes at"), {
      target: { value: "2026-12-20T09:00" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "after the opening time",
    );
    fireEvent.change(within(dialog).getByLabelText("Opens at"), {
      target: { value: "" },
    });
    fireEvent.change(within(dialog).getByLabelText("Closes at"), {
      target: { value: "" },
    });
    fireEvent.change(within(dialog).getByLabelText("Time limit (minutes)"), {
      target: { value: "" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent(
      "Set an opening time",
    );
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("warns that a later closing time hides the look-back again", async () => {
    mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz({}, { review_open: true }) },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(
      within(await panel()).getByRole("button", { name: "Change times…" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Change the exam schedule",
    });
    expect(dialog).not.toHaveTextContent("look back");
    fireEvent.change(within(dialog).getByLabelText("Closes at"), {
      target: { value: "2099-01-01T10:00" },
    });
    expect(dialog).toHaveTextContent(
      "1 learner can look back at their answers now. With this closing time, that is hidden again",
    );
  });

  it("goes back to the course’s times after confirming", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: {
        body: quiz({ set_here: true, time_limit_minutes: 30 }),
      },
      [`DELETE ${URL}schedule/`]: { body: { schedule: quiz().schedule } },
    });
    renderAt("/admin/results/quizzes/6");
    const region = await panel();
    expect(region).toHaveTextContent("Set here.");
    fireEvent.click(
      within(region).getByRole("button", { name: "Use the course’s times" }),
    );
    const dialog = screen.getByRole("alertdialog", {
      name: "Use the course’s times?",
    });
    expect(dialog).toHaveTextContent("60 min each");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Use the course’s times" }),
    );
    await waitFor(() =>
      expect(calls).toContainEqual(
        expect.objectContaining({ method: "DELETE", path: `${URL}schedule/` }),
      ),
    );
  });

  it("shows the times but no buttons to someone who can’t run exams", async () => {
    mockApi([VIEW], { [`GET ${URL}`]: { body: quiz({ set_here: true }) } });
    renderAt("/admin/results/quizzes/6");
    const region = await panel();
    expect(within(region).queryByRole("button")).toBeNull();
  });

  it("hides a quiz from learners until it opens, shown a few hours early", async () => {
    const calls = mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: { body: quiz() },
      [`PUT ${URL}schedule/`]: {
        body: { schedule: quiz({ set_here: true }).schedule },
      },
    });
    renderAt("/admin/results/quizzes/6");
    fireEvent.click(
      within(await panel()).getByRole("button", { name: "Change times…" }),
    );
    const dialog = screen.getByRole("dialog", {
      name: "Change the exam schedule",
    });
    expect(within(dialog).queryByLabelText("Show it to learners")).toBeNull();
    fireEvent.click(
      within(dialog).getByLabelText("Hide from learners until it opens"),
    );
    fireEvent.change(within(dialog).getByLabelText("Show it to learners"), {
      target: { value: "2" },
    });
    expect(dialog).toHaveTextContent("can’t start it before it opens");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await screen.findByText("Saved. It applies from now.");
    expect(calls).toContainEqual(
      expect.objectContaining({
        method: "PUT",
        body: expect.objectContaining({
          hidden_until_open: true,
          show_hours_before: 2,
        }),
      }),
    );
  });

  it("says when a hidden quiz is shown, or that it waits for an opening time", async () => {
    mockApi([VIEW, MANAGE], {
      [`GET ${URL}`]: {
        body: quiz({
          set_here: true,
          hidden_until_open: true,
          show_hours_before: 0,
          shown_from: null,
          opens_at: null,
        }),
      },
    });
    renderAt("/admin/results/quizzes/6");
    expect(await panel()).toHaveTextContent(
      "Hidden from learners until you set an opening time",
    );
  });
});
