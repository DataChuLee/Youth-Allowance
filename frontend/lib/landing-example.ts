import type { Source } from "./types";

/**
 * 소개 페이지의 고정 답변 예시. API를 부르지 않는다.
 * 인용은 backend/app/rules/spending.yaml 월세 항목·기본 규칙의 책자 원문(원문 검사 대상)을 그대로 쓰고,
 * 답변 문장은 그 규칙(체크카드 결제 가능, 계좌이체는 증빙 제출 시 인정)과 어긋나지 않게 쓴다.
 * 인용이 yaml과 같은지는 __tests__/landing-page.test.tsx가 검사한다.
 */
const BOOKLET = "청년수당 참여자 안내책자";

function bookletSource(page: number, excerpt: string, index: number): Source {
  return { type: "pdf", title: BOOKLET, page, excerpt, chunk_id: `landing-${index}`, score: 1 };
}

export const LANDING_EXAMPLE = {
  question: "월세도 낼 수 있나요?",
  answer:
    "네, 월세는 청년수당 체크카드로 낼 수 있어요. 계좌이체로 냈다면 임대차계약서와 이체확인증(해당자는 주민등록등본도)을 증빙으로 내야 인정돼요.",
  sources: [
    bookletSource(12, "월세, 관리비, 공과금(세금 및 연금 제외), 주거 관련 대출 원금 및 이자 등", 0),
    bookletSource(13, "월세 ① 임대차계약서 ② 이체확인증 ③주민등록등본(해당자만)", 1),
    bookletSource(
      13,
      "현금 사용(계좌이체)은 주거비, 생활공과금, 교육비 등 3개 항목에서 증빙서류를 제출한 경우에만 인정됩니다.",
      2,
    ),
  ] satisfies Source[],
};
