"use client";

import { useEffect, useRef, useState } from "react";

import { ChatInput } from "../components/ChatInput";
import { MessageList, type ChatMessage } from "../components/MessageList";
import { QuickQuestionBar } from "../components/QuickQuestionBar";
import { streamChatMessage } from "../lib/api";
import { getOrCreateThreadId } from "../lib/session";
import type { ConversationMessage } from "../lib/types";

const GREETING =
  "청년수당을 쓰다 헷갈리는 점을 물어보세요. 안내책자 몇 쪽에 있는지도 함께 알려드려요.";
// fetch가 서버에 닿지 못하면 브라우저가 TypeError("Failed to fetch")를 던진다. 원문 대신 할 일을 알려 준다.
const CONNECTION_ERROR = "답변 서버에 연결하지 못했습니다. 잠시 후 다시 보내 주세요.";

// 공공서비스로서 근거의 한계와 개인정보 주의를 알린다.
// "대화를 저장하지 않는다"는 쓰지 않는다: 질문과 최근 대화는 매 요청 OpenAI로 전송되고,
// 실행 환경에 LANGSMITH_TRACING이 켜져 있으면 LangSmith에도 남는다(backend 코드로 보장할 수 없음).
const INPUT_NOTE =
  "안내책자를 바탕으로 한 안내입니다. 최종 판단은 청년수당 담당 기관에 확인하세요. 이름·연락처 같은 개인정보는 입력하지 마세요.";

type FailedRequest = { message: string; question: string };

export default function Page() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [failure, setFailure] = useState<FailedRequest | null>(null);
  const inFlightRef = useRef(false);
  const threadIdRef = useRef<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const wasLoadingRef = useRef(false);

  // 질문을 보내면 내 질문을 화면 위쪽에 맞춰, 그 아래로 답이 이어지게 한다.
  // 답이 끝날 때는 스크롤하지 않는다(위쪽을 읽는 사람을 아래로 끌어내리지 않게).
  useEffect(() => {
    const questions = document.querySelectorAll<HTMLElement>(".conversation .message.user");
    questions[questions.length - 1]?.scrollIntoView?.({ block: "start", behavior: scrollBehavior() });
  }, [messages.length]);

  useEffect(() => {
    if (failure) endRef.current?.scrollIntoView?.({ block: "end", behavior: scrollBehavior() });
  }, [failure]);

  // 응답이 끝나면 포커스를 돌려준다(보내기·다시 보내기 버튼이 비활성화·제거되며 포커스를 잃기 때문).
  // 실패했으면 [다시 보내기], 아니면 입력창. 휴대폰은 키보드가 답을 가리므로 마우스·키보드 환경에서만.
  useEffect(() => {
    if (wasLoadingRef.current && !isLoading && window.matchMedia?.("(pointer: fine)").matches) {
      const target = failure ? ".retry-button" : "#question-input";
      document.querySelector<HTMLElement>(target)?.focus();
    }
    wasLoadingRef.current = isLoading;
  }, [isLoading, failure]);

  async function ask(question: string, { retry = false } = {}) {
    if (inFlightRef.current) return;

    inFlightRef.current = true;
    // 다시 보내기는 실패한 질문 말풍선을 지우고 같은 질문을 새로 보낸다(말풍선 중복 방지).
    const base = retry ? dropLastTurn(messages) : messages;
    const history = buildConversationHistory(base);
    const threadId = threadIdRef.current ?? getOrCreateThreadId();
    threadIdRef.current = threadId;
    setFailure(null);
    setIsLoading(true);
    setMessages((current) => [
      ...(retry ? dropLastTurn(current) : current),
      { role: "user", content: question },
      { role: "assistant", content: "", isStreaming: true },
    ]);

    try {
      const response = await streamChatMessage(
        question,
        {
          onToken: (token) => {
            setMessages((current) =>
              updateStreamingAssistant(current, (message) => ({
                ...message,
                content: message.content + token,
              })),
            );
          },
        },
        { threadId, history },
      );
      setMessages((current) =>
        updateStreamingAssistant(current, (message) => ({
          ...message,
          content: response.answer || message.content,
          response,
          isStreaming: false,
        })),
      );
    } catch (err) {
      setMessages(removeEmptyStreamingAssistant);
      setFailure({ message: describeError(err), question });
    } finally {
      inFlightRef.current = false;
      setIsLoading(false);
    }
  }

  return (
    <div className="app">
      <header className="app-header">
        <div className="app-header-inner">
          <img
            alt="청년몽땅정보통"
            className="brand-wordmark"
            height="47"
            src="/logo-wordmark.png"
            width="195"
          />
          <div className="app-title">
            <h1>청년수당 상담</h1>
            <p>2026 참여자 안내책자 기준</p>
          </div>
        </div>
      </header>

      <main className="conversation" aria-label="청년수당 상담 대화">
        <div className="message assistant greeting">
          <p>{GREETING}</p>
          {messages.length === 0 ? (
            <QuickQuestionBar disabled={isLoading} onSelect={(question) => ask(question)} />
          ) : null}
        </div>

        <MessageList isLoading={isLoading} messages={messages} />

        {failure ? (
          <div className="message notice" role="alert">
            <p>{failure.message}</p>
            <button
              className="retry-button"
              disabled={isLoading}
              onClick={() => ask(failure.question, { retry: true })}
              type="button"
            >
              다시 보내기
            </button>
          </div>
        ) : null}
        <div ref={endRef} />
      </main>

      <div className="input-dock">
        <ChatInput disabled={isLoading} onSubmit={(question) => ask(question)} />
        <p className="input-note" id="question-input-note">
          {INPUT_NOTE}
        </p>
      </div>
    </div>
  );
}

function scrollBehavior(): ScrollBehavior {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
}

// shortcut: TypeError를 모두 연결 실패로 본다(코드 버그의 TypeError도 같은 문구). 오류 종류가 늘면 api.ts에서 구분
function describeError(err: unknown): string {
  if (err instanceof TypeError) return CONNECTION_ERROR;
  return err instanceof Error ? err.message : "요청에 실패했습니다.";
}

function dropLastTurn(messages: ChatMessage[]): ChatMessage[] {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "user") return messages.slice(0, index);
  }
  return messages;
}

function buildConversationHistory(messages: ChatMessage[]): ConversationMessage[] {
  return messages
    .filter(
      (message) =>
        message.content && (message.role === "user" || !message.isStreaming),
    )
    .map((message) => ({ role: message.role, content: message.content }))
    .slice(-4);
}

function updateStreamingAssistant(
  messages: ChatMessage[],
  update: (
    message: Extract<ChatMessage, { role: "assistant" }>,
  ) => Extract<ChatMessage, { role: "assistant" }>,
): ChatMessage[] {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];

    if (message.role === "assistant" && message.isStreaming) {
      const next = [...messages];
      next[index] = update(message);
      return next;
    }
  }

  return messages;
}

function removeEmptyStreamingAssistant(messages: ChatMessage[]): ChatMessage[] {
  return messages.filter(
    (message) => !(message.role === "assistant" && message.isStreaming && !message.content),
  );
}
