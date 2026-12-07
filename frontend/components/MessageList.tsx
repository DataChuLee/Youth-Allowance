import type { ChatResponse } from "../lib/types";
import { AnswerContent } from "./AnswerContent";
import { SourceList } from "./SourceList";

export type ChatMessage =
  | { role: "user"; content: string }
  | {
      role: "assistant";
      content: string;
      response?: ChatResponse;
      isStreaming?: boolean;
    };

export function MessageList({
  isLoading = false,
  messages,
}: {
  isLoading?: boolean;
  messages: ChatMessage[];
}) {
  const hasEmptyStreamingAssistant = messages.some(
    (message) => message.role === "assistant" && message.isStreaming && !message.content,
  );

  return (
    <>
      {messages.map((message, index) => {
        const isStreamingPlaceholder =
          message.role === "assistant" && message.isStreaming && !message.content;

        return (
          <div
            aria-live={isStreamingPlaceholder ? "polite" : undefined}
            className={`message ${message.role}${isStreamingPlaceholder ? " loading" : ""}`}
            key={`${message.role}-${index}`}
            role={isStreamingPlaceholder ? "status" : undefined}
          >
            {message.role === "assistant" ? (
              <>
                {message.response ? <AnswerStatus status={message.response.status} /> : null}
                {message.content ? (
                  <AnswerContent content={message.content} />
                ) : message.isStreaming ? (
                  <LoadingContent />
                ) : null}
                {message.response ? <SourceList sources={message.response.sources} /> : null}
              </>
            ) : (
              <p>{message.content}</p>
            )}
          </div>
        );
      })}
      {isLoading && !hasEmptyStreamingAssistant ? (
        <div aria-live="polite" className="message assistant loading" role="status">
          <LoadingContent />
        </div>
      ) : null}
    </>
  );
}

// API가 주는 status만 옮긴다. 가능/조건부 판정은 API에 없으므로 표시하지 않는다(SPEC).
const STATUS_LABELS: Partial<Record<ChatResponse["status"], { label: string; tone: string }>> = {
  blocked_by_policy: { label: "사용 제한 항목", tone: "danger" },
  insufficient_pdf_evidence: { label: "책자에서 근거를 찾지 못함", tone: "warn" },
};

function AnswerStatus({ status }: { status: ChatResponse["status"] }) {
  const info = STATUS_LABELS[status];
  if (!info) return null;
  return <p className={`answer-status ${info.tone}`}>{info.label}</p>;
}

// 실제 진행 단계를 받지 않으므로 한 문구만 보인다 (DESIGN.md 원칙 4: 없는 정보를 만들지 않는다)
const LOADING_MESSAGE = "안내책자에서 근거를 찾고 있습니다";

function LoadingContent() {
  return (
    <div className="loading-content">
      <span className="loading-dots" aria-hidden="true">
        <span />
        <span />
        <span />
      </span>
      <p>{LOADING_MESSAGE}</p>
    </div>
  );
}
