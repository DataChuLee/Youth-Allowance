import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { SourceList } from "../components/SourceList";
import { groupSourcesByPage } from "../lib/sources";
import type { Source } from "../lib/types";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function source(page: number, excerpt: string, chunk_id = `chunk-${page}`): Source {
  return { type: "pdf", title: "청년수당 참여자 안내책자", page, excerpt, chunk_id, score: 0.8 };
}

test("groups sources by page in order of first appearance", () => {
  const groups = groupSourcesByPage([
    source(13, "첫 인용"),
    source(12, "둘째 인용"),
    source(13, "셋째 인용"),
  ]);

  expect(groups.map((group) => group.page)).toEqual([13, 12]);
  expect(groups[0].excerpts).toEqual(["첫 인용", "셋째 인용"]);
});

test("drops repeated excerpts within the same page", () => {
  const groups = groupSourcesByPage([source(13, "같은 인용"), source(13, "같은 인용", "chunk-x")]);

  expect(groups[0].excerpts).toEqual(["같은 인용"]);
});

test("shows one tab per page and opens all quotes of that page", () => {
  render(
    <SourceList
      sources={[source(13, "현금 사용 인용"), source(12, "월세 인용"), source(13, "현금인출 인용")]}
    />,
  );

  expect(screen.getAllByRole("button", { name: /쪽 근거 보기/ })).toHaveLength(2);
  expect(screen.queryByText("현금 사용 인용")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "13쪽 근거 보기" }));

  expect(screen.getByText("현금 사용 인용")).toBeInTheDocument();
  expect(screen.getByText("현금인출 인용")).toBeInTheDocument();
  expect(screen.queryByText("월세 인용")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "12쪽 근거 보기" }));

  expect(screen.getByRole("button", { name: "13쪽 근거 보기" })).toHaveAttribute(
    "aria-expanded",
    "false",
  );
  expect(screen.getByText("월세 인용")).toBeInTheDocument();
  expect(screen.queryByText("현금 사용 인용")).not.toBeInTheDocument();
});

test("renders duplicate chunk sources without React key warnings", () => {
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

  render(<SourceList sources={[source(12, "a", "same"), source(12, "b", "same")]} />);
  fireEvent.click(screen.getByRole("button", { name: "12쪽 근거 보기" }));

  expect(
    consoleError.mock.calls.filter(([message]) =>
      String(message).includes("Encountered two children with the same key"),
    ),
  ).toHaveLength(0);
});

test("renders nothing without sources", () => {
  const { container } = render(<SourceList sources={[]} />);

  expect(container).toBeEmptyDOMElement();
});
