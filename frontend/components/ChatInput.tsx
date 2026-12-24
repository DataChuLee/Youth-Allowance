import { FormEvent, useState } from "react";

// 서버의 질문 길이 제한(backend/app/api/routes.py)과 같아야 한다.
const MAX_QUESTION_LENGTH = 1000;

export function ChatInput({
  disabled,
  onSubmit,
}: {
  disabled: boolean;
  onSubmit: (question: string) => void;
}) {
  const [value, setValue] = useState("");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const question = value.trim();
    if (!question) return;
    onSubmit(question);
    setValue("");
  }

  return (
    <form className="chat-input" onSubmit={handleSubmit}>
      <input
        id="question-input"
        aria-label="청년수당 질문"
        aria-describedby="question-input-note"
        disabled={disabled}
        maxLength={MAX_QUESTION_LENGTH}
        onChange={(event) => setValue(event.target.value)}
        placeholder="예: 월세도 낼 수 있나요?"
        value={value}
      />
      <button disabled={disabled} type="submit">
        보내기
      </button>
    </form>
  );
}
