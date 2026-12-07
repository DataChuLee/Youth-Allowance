import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import LandingPage from "../app/page";
import { sendChatMessage, streamChatMessage } from "../lib/api";
import { LANDING_EXAMPLE } from "../lib/landing-example";

vi.mock("../lib/api", () => ({ sendChatMessage: vi.fn(), streamChatMessage: vi.fn() }));

afterEach(() => {
  cleanup();
});

test("landing shows headline, description and a start link to /chat", () => {
  render(<LandingPage />);

  expect(
    screen.getByRole("heading", {
      level: 1,
      name: "청년수당을 어디에 써도 되는지, 안내책자에서 찾아 드려요",
    }),
  ).toBeInTheDocument();
  const startLinks = screen.getAllByRole("link", { name: "상담 시작하기" });
  expect(startLinks.length).toBeGreaterThanOrEqual(1);
  for (const link of startLinks) expect(link).toHaveAttribute("href", "/chat");
});

test("landing example shows page tabs that expand and collapse booklet quotes", () => {
  render(<LandingPage />);

  const example = screen.getByRole("figure", { name: /답변 예시/ });
  expect(within(example).getByText("월세도 낼 수 있나요?")).toBeInTheDocument();
  const tab12 = within(example).getByRole("button", { name: "12쪽 근거 보기" });
  const tab13 = within(example).getByRole("button", { name: "13쪽 근거 보기" });
  expect(tab12).toHaveAttribute("aria-expanded", "false");
  expect(tab13).toHaveAttribute("aria-expanded", "false");

  fireEvent.click(tab12);
  expect(tab12).toHaveAttribute("aria-expanded", "true");
  expect(
    within(example).getByText("월세, 관리비, 공과금(세금 및 연금 제외), 주거 관련 대출 원금 및 이자 등"),
  ).toBeInTheDocument();

  fireEvent.click(tab12);
  expect(tab12).toHaveAttribute("aria-expanded", "false");
  expect(within(example).queryByText(/주거 관련 대출 원금/)).not.toBeInTheDocument();
});

// 예시 인용은 책자 원문이어야 한다: 원문 검사가 있는 spending.yaml 인용과 글자가 같은지 확인
test("landing example quotes match booklet quotes in spending.yaml", () => {
  const yaml = readFileSync(resolve(__dirname, "../../backend/app/rules/spending.yaml"), "utf-8");

  expect(LANDING_EXAMPLE.sources.length).toBeGreaterThan(0);
  for (const source of LANDING_EXAMPLE.sources) {
    expect(yaml).toContain(`{page: ${source.page}, quote: "${source.excerpt}"}`);
  }
});

test("landing does not call the answer API", () => {
  render(<LandingPage />);

  fireEvent.click(screen.getByRole("button", { name: "12쪽 근거 보기" }));
  expect(streamChatMessage).not.toHaveBeenCalled();
  expect(sendChatMessage).not.toHaveBeenCalled();
});

test("landing lists what the service answers and does not, with the final-judgement notice", () => {
  render(<LandingPage />);

  const answers = screen.getByRole("region", { name: "답하는 것" });
  const notAnswers = screen.getByRole("region", { name: "답하지 못하는 것" });
  expect(within(answers).getAllByRole("listitem").length).toBeGreaterThan(0);
  expect(within(notAnswers).getAllByRole("listitem").length).toBeGreaterThan(0);
  expect(screen.getByText(/최종 판단은 청년수당 담당 기관에 확인하세요/)).toBeInTheDocument();
  expect(screen.getByText(/개인정보는 입력하지 마세요/)).toBeInTheDocument();
});

// 생성형 디자인 흔적을 쓰지 않는다 (SPEC 디자인 요구)
test("landing has no arrow glyphs or single-word accents in the headline", () => {
  const { container } = render(<LandingPage />);

  expect(container.textContent).not.toMatch(/→/);
  expect(container.querySelector("h1 em, h1 strong, h1 span")).toBeNull();
});
