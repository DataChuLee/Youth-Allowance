const QUESTIONS = [
  "청년수당 사용처를 알려 주세요",
  "활동기록서는 어떻게 제출하나요?",
  "현금으로도 사용할 수 있나요?",
];

export function QuickQuestionBar({
  disabled,
  onSelect,
}: {
  disabled: boolean;
  onSelect: (question: string) => void;
}) {
  return (
    <div className="quick-question-bar" role="group" aria-label="빠른 질문">
      {QUESTIONS.map((question) => (
        <button disabled={disabled} key={question} onClick={() => onSelect(question)} type="button">
          {question}
        </button>
      ))}
    </div>
  );
}
