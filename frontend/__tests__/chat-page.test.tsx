import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import Page from "../app/chat/page";
import { ApiError, streamChatMessage } from "../lib/api";

vi.mock("../lib/api", async (importOriginal) => ({
  ApiError: (await importOriginal<typeof import("../lib/api")>()).ApiError,
  sendChatMessage: vi.fn(),
  streamChatMessage: vi.fn(),
}));

const streamChatMessageMock = vi.mocked(streamChatMessage);

beforeEach(() => {
  streamChatMessageMock.mockReset();
  window.sessionStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  cleanup();
});

test("renders chatbot interface with brand header and greeting", () => {
  render(<Page />);

  expect(screen.getByRole("img", { name: "청년몽땅정보통 소개로" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "청년수당 상담" })).toBeInTheDocument();
  expect(screen.getByText("2026 참여자 안내책자 기준")).toBeInTheDocument();
  expect(
    screen.getByText(
      "청년수당을 쓰다 헷갈리는 점을 물어보세요. 안내책자 몇 쪽에 있는지도 함께 알려드려요.",
    ),
  ).toBeInTheDocument();
  expect(
    screen.getByText(
      "안내책자를 바탕으로 한 안내입니다. 최종 판단은 청년수당 담당 기관에 확인하세요. 이름·연락처 같은 개인정보는 입력하지 마세요.",
    ),
  ).toBeInTheDocument();
  expect(screen.getByLabelText("청년수당 질문")).toHaveAccessibleDescription(
    /개인정보는 입력하지 마세요/,
  );
  // 질문은 OpenAI(와 설정에 따라 LangSmith)로 전송되므로 저장 관련 약속은 하지 않는다
  expect(screen.queryByText(/저장하지 않/)).not.toBeInTheDocument();
  expect(screen.queryByText(/AI Assistant/)).not.toBeInTheDocument();
  expect(screen.queryByText("PDF 안내책자 기반 답변")).not.toBeInTheDocument();
  expect(screen.getByLabelText("청년수당 질문")).toBeInTheDocument();
  expect(screen.getByPlaceholderText("예: 월세도 낼 수 있나요?")).toBeInTheDocument();
  for (const question of [
    "청년수당 사용처를 알려 주세요",
    "활동기록서는 어떻게 제출하나요?",
    "현금으로도 사용할 수 있나요?",
  ]) {
    expect(screen.getByRole("button", { name: question })).toBeInTheDocument();
  }
});

test("chat header logo links back to the introduction page", () => {
  render(<Page />);

  expect(screen.getByRole("link", { name: "청년몽땅정보통 소개로" })).toHaveAttribute(
    "href",
    "/",
  );
  // 서비스 이름(h1)은 링크 밖에 둔다
  expect(screen.getByRole("heading", { level: 1, name: "청년수당 상담" }).closest("a")).toBeNull();
});

test("disables input while a request is in flight", () => {
  streamChatMessageMock.mockReturnValue(new Promise(() => {}));
  render(<Page />);

  fireEvent.click(screen.getByText("청년수당 사용처를 알려 주세요"));

  expect(streamChatMessageMock).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("status")).toHaveTextContent("안내책자에서 근거를 찾고 있습니다");
  expect(screen.getByLabelText("청년수당 질문")).toBeDisabled();
  expect(screen.getByRole("button", { name: "보내기" })).toBeDisabled();
  expect(screen.queryByText("활동기록서는 어떻게 제출하나요?")).not.toBeInTheDocument();
});

// 실제 진행과 무관한 단계·키워드 문구를 보이지 않는다 (DESIGN.md 원칙 4)
test("loading shows one plain message without timed fake stages", () => {
  vi.useFakeTimers();
  streamChatMessageMock.mockReturnValue(new Promise(() => {}));
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "청년수당으로 배달의 민족 결제해도 돼?" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  for (const elapsed of [0, 2000, 3000]) {
    act(() => {
      vi.advanceTimersByTime(elapsed);
    });
    expect(screen.getByRole("status")).toHaveTextContent(/^안내책자에서 근거를 찾고 있습니다$/);
  }
  expect(screen.queryByText(/질문을 분석하고 있습니다/)).not.toBeInTheDocument();
  expect(screen.queryByText(/배달앱·식비/)).not.toBeInTheDocument();
});

test("renders assistant answer with source after submit", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("사용처");
    onToken(" 답변");
    return {
    answer: "사용처 답변",
    sources: [
      {
        type: "pdf",
        title: "청년수당 참여자 안내책자",
        page: 12,
        excerpt: "사용처 관련 문단",
        chunk_id: "pdf-page-12-chunk-2",
        score: 0.9,
      },
    ],
    status: "answered_from_pdf",
    needs_external_search: false,
    intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "사용처 알려줘" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("사용처 답변")).toBeInTheDocument();
  });
  expect(screen.getByRole("button", { name: "12쪽 근거 보기" })).toBeInTheDocument();
});

test("renders streamed assistant tokens before final sources", async () => {
  let resolveStream: (value: Awaited<ReturnType<typeof streamChatMessage>>) => void = () => {};
  streamChatMessageMock.mockImplementation((_question, { onToken }) => {
    onToken("청년수당은");
    onToken(" 사용 가능합니다.");
    return new Promise((resolve) => {
      resolveStream = resolve;
    });
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "사용처 알려줘" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("청년수당은 사용 가능합니다.")).toBeInTheDocument();
  });
  expect(screen.queryByRole("button", { name: "12쪽 근거 보기" })).not.toBeInTheDocument();

  resolveStream({
    answer: "청년수당은 사용 가능합니다.",
    sources: [
      {
        type: "pdf",
        title: "청년수당 참여자 안내책자",
        page: 12,
        excerpt: "사용처 관련 문단",
        chunk_id: "pdf-page-12-chunk-2",
        score: 0.9,
      },
    ],
    status: "answered_from_pdf",
    needs_external_search: false,
    intent: "rag",
  });

  await waitFor(() => {
    expect(screen.getByRole("button", { name: "12쪽 근거 보기" })).toBeInTheDocument();
  });
});

test("does not append a later answer to a partial failed stream", async () => {
  streamChatMessageMock
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("부분 답변");
      throw new Error("스트리밍 오류");
    })
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("새 답변");
      return {
        answer: "새 답변",
        sources: [],
        status: "answered_from_pdf",
        needs_external_search: false,
        intent: "rag",
      };
    });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "첫 질문" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("부분 답변")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("스트리밍 오류");
  });

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "두 번째 질문" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("새 답변")).toBeInTheDocument();
  });
  expect(screen.queryByText("부분 답변새 답변")).not.toBeInTheDocument();
});

test("renders assistant markdown markers as readable answer content", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    const answer =
      "청년수당은 참여자의 진로탐색과 구직활동에 필요한 비용으로 사용할 수 있습니다.\n\n1. **주거비**: 월세와 관리비\n2. **생활비**: 식비와 교통비";
    onToken(answer);
    return {
    answer:
      "청년수당은 참여자의 진로탐색과 구직활동에 필요한 비용으로 사용할 수 있습니다.\n\n1. **주거비**: 월세와 관리비\n2. **생활비**: 식비와 교통비",
    sources: [],
    status: "answered_from_pdf",
    needs_external_search: false,
    intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "청년수당 사용처 알려줘" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("주거비")).toBeInTheDocument();
  });

  expect(screen.queryByText(/\*\*주거비\*\*/)).not.toBeInTheDocument();
  expect(screen.getByText("월세와 관리비")).toBeInTheDocument();
  expect(screen.getByText("생활비")).toBeInTheDocument();
  expect(screen.getByText("식비와 교통비")).toBeInTheDocument();
});

test("keeps source excerpts collapsed until evidence is opened", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("체크카드 직접 결제 조건으로 사용할 수 있습니다.");
    return {
    answer: "체크카드 직접 결제 조건으로 사용할 수 있습니다.",
    sources: [
      {
        type: "pdf",
        title: "청년수당 참여자 안내책자",
        page: 12,
        excerpt: "청년수당 지원금은 반드시 체크카드로 사용해야 합니다.",
        chunk_id: "pdf-page-12-chunk-2",
        score: 0.9,
      },
    ],
    status: "answered_from_pdf",
    needs_external_search: false,
    intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "배달앱 결제 가능해?" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  const tab = await screen.findByRole("button", { name: "12쪽 근거 보기" });
  expect(tab).toHaveAttribute("aria-expanded", "false");
  expect(
    screen.queryByText("청년수당 지원금은 반드시 체크카드로 사용해야 합니다."),
  ).not.toBeInTheDocument();

  fireEvent.click(tab);

  expect(tab).toHaveAttribute("aria-expanded", "true");
  expect(
    screen.getByText("청년수당 지원금은 반드시 체크카드로 사용해야 합니다."),
  ).toBeInTheDocument();

  fireEvent.click(tab);

  expect(tab).toHaveAttribute("aria-expanded", "false");
  expect(
    screen.queryByText("청년수당 지원금은 반드시 체크카드로 사용해야 합니다."),
  ).not.toBeInTheDocument();
});

test("renders general answer without source list", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("안녕하세요. 청년수당 안내를 도와드리는 챗봇입니다.");
    return {
    answer: "안녕하세요. 청년수당 안내를 도와드리는 챗봇입니다.",
    sources: [],
    status: "general_answer",
    needs_external_search: false,
    intent: "general_answer",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "안녕?" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("안녕하세요. 청년수당 안내를 도와드리는 챗봇입니다.")).toBeInTheDocument();
  });
  expect(screen.queryByRole("button", { name: /쪽 근거 보기/ })).not.toBeInTheDocument();
  expect(screen.queryByText("사용 제한 항목")).not.toBeInTheDocument();
  expect(screen.queryByText("책자에서 근거를 찾지 못함")).not.toBeInTheDocument();
});

test("renders blocked policy answer with restriction label and sources", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("간편결제는 사용하기 어렵습니다.");
    return {
    answer: "간편결제는 사용하기 어렵습니다.",
    sources: [
      {
        type: "pdf",
        title: "청년수당 참여자 안내책자",
        page: 7,
        excerpt: "카카오페이, 네이버페이 등 간편결제 불가",
        chunk_id: "pdf-page-7-chunk-1",
        score: 0.9,
      },
    ],
    status: "blocked_by_policy",
    needs_external_search: false,
    intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "청년수당으로 카카오페이 결제해도 돼?" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  await waitFor(() => {
    expect(screen.getByText("간편결제는 사용하기 어렵습니다.")).toBeInTheDocument();
  });
  expect(screen.getByText("사용 제한 항목")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "7쪽 근거 보기" })).toBeInTheDocument();
});

test("marks answers the booklet could not support", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("안내책자에서 근거를 찾지 못했습니다.");
    return {
      answer: "안내책자에서 근거를 찾지 못했습니다.",
      sources: [],
      status: "insufficient_pdf_evidence",
      needs_external_search: true,
      intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "해외에서 살아도 돼?" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));

  expect(await screen.findByText("책자에서 근거를 찾지 못함")).toBeInTheDocument();
  expect(screen.queryByText("사용 제한 항목")).not.toBeInTheDocument();
});

function answer(text: string) {
  return {
    answer: text,
    sources: [],
    status: "answered_from_pdf" as const,
    needs_external_search: false,
    intent: "rag" as const,
  };
}

async function submit(question: string) {
  fireEvent.change(screen.getByLabelText("청년수당 질문"), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
}

test("does not mark ordinary booklet answers with a status label", async () => {
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("근거 있는 답변");
    return answer("근거 있는 답변");
  });
  render(<Page />);

  await submit("월세 돼?");

  expect(await screen.findByText("근거 있는 답변")).toBeInTheDocument();
  expect(screen.queryByText("사용 제한 항목")).not.toBeInTheDocument();
  expect(screen.queryByText("책자에서 근거를 찾지 못함")).not.toBeInTheDocument();
});

test("shows the message the server sent when the request fails", async () => {
  streamChatMessageMock.mockRejectedValueOnce(
    new ApiError("index_missing", "검색 인덱스가 준비되지 않았습니다."),
  );
  render(<Page />);

  await submit("현금으로도 사용할 수 있나요?");

  expect(await screen.findByRole("alert")).toHaveTextContent("검색 인덱스가 준비되지 않았습니다.");
  expect(screen.getByRole("button", { name: "다시 보내기" })).toBeInTheDocument();
});

test("retry keeps earlier turns in history and drops the failed partial answer", async () => {
  streamChatMessageMock
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("첫 답변");
      return answer("첫 답변");
    })
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("끊긴 답");
      throw new TypeError("Failed to fetch");
    })
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("다시 받은 답변");
      return answer("다시 받은 답변");
    });
  render(<Page />);

  await submit("첫 질문");
  await screen.findByText("첫 답변");
  await submit("두 번째 질문");
  await screen.findByRole("alert");
  expect(screen.getByText("끊긴 답")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "다시 보내기" }));

  expect(await screen.findByText("다시 받은 답변")).toBeInTheDocument();
  expect(screen.queryByText("끊긴 답")).not.toBeInTheDocument();
  expect(screen.getAllByText("두 번째 질문")).toHaveLength(1);
  expect(streamChatMessageMock.mock.calls[2][2]?.history).toEqual([
    { role: "user", content: "첫 질문" },
    { role: "assistant", content: "첫 답변" },
  ]);
});

test("returns focus to the input after an answer on pointer devices", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: fine)" }));
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("답변");
    return answer("답변");
  });
  render(<Page />);

  fireEvent.click(screen.getByRole("button", { name: "현금으로도 사용할 수 있나요?" }));

  await screen.findByText("답변");
  await waitFor(() => expect(screen.getByLabelText("청년수당 질문")).toHaveFocus());
});

test("does not pull focus to the input on touch devices", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: coarse)" }));
  streamChatMessageMock.mockImplementation(async (_question, { onToken }) => {
    onToken("답변");
    return answer("답변");
  });
  render(<Page />);

  fireEvent.click(screen.getByRole("button", { name: "현금으로도 사용할 수 있나요?" }));

  await screen.findByText("답변");
  expect(screen.getByLabelText("청년수당 질문")).not.toHaveFocus();
});

test("moves focus to the retry button after a failure on pointer devices", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(pointer: fine)" }));
  streamChatMessageMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  render(<Page />);

  fireEvent.click(screen.getByRole("button", { name: "현금으로도 사용할 수 있나요?" }));

  await screen.findByRole("alert");
  await waitFor(() => expect(screen.getByRole("button", { name: "다시 보내기" })).toHaveFocus());
});

test("explains a connection failure and resends the same question once", async () => {
  streamChatMessageMock
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockImplementationOnce(async (_question, { onToken }) => {
      onToken("다시 받은 답변");
      return {
        answer: "다시 받은 답변",
        sources: [],
        status: "answered_from_pdf",
        needs_external_search: false,
        intent: "rag",
      };
    });
  render(<Page />);

  fireEvent.click(screen.getByRole("button", { name: "현금으로도 사용할 수 있나요?" }));

  expect(await screen.findByRole("alert")).toHaveTextContent(
    "답변 서버에 연결하지 못했습니다. 잠시 후 다시 보내 주세요.",
  );
  expect(screen.queryByText("Failed to fetch")).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "다시 보내기" }));

  expect(await screen.findByText("다시 받은 답변")).toBeInTheDocument();
  expect(streamChatMessageMock).toHaveBeenCalledTimes(2);
  expect(streamChatMessageMock.mock.calls[1][0]).toBe("현금으로도 사용할 수 있나요?");
  expect(streamChatMessageMock.mock.calls[1][2]?.history).toEqual([]);
  expect(screen.getAllByText("현금으로도 사용할 수 있나요?")).toHaveLength(1);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("keeps one thread id and sends bounded history within the same tab", async () => {
  streamChatMessageMock.mockImplementation(async (question, { onToken }) => {
    const answer = `${question} 답변`;
    onToken(answer);
    return {
      answer,
      sources: [],
      status: "answered_from_pdf",
      needs_external_search: false,
      intent: "rag",
    };
  });
  render(<Page />);

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "첫 질문" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  await waitFor(() => expect(screen.getByText("첫 질문 답변")).toBeInTheDocument());

  fireEvent.change(screen.getByLabelText("청년수당 질문"), {
    target: { value: "두 번째 질문" },
  });
  fireEvent.click(screen.getByRole("button", { name: "보내기" }));
  await waitFor(() => expect(screen.getByText("두 번째 질문 답변")).toBeInTheDocument());

  const firstOptions = streamChatMessageMock.mock.calls[0][2];
  const secondOptions = streamChatMessageMock.mock.calls[1][2];
  expect(firstOptions?.threadId).toBeTruthy();
  expect(secondOptions?.threadId).toBe(firstOptions?.threadId);
  expect(firstOptions?.history).toEqual([]);
  expect(secondOptions?.history).toEqual([
    { role: "user", content: "첫 질문" },
    { role: "assistant", content: "첫 질문 답변" },
  ]);
});

test("question input stops at 1,000 characters like the server", () => {
  render(<Page />);

  expect(screen.getByLabelText("청년수당 질문")).toHaveAttribute("maxlength", "1000");
});
