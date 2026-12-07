import Link from "next/link";
import type { Metadata } from "next";

import { AppHeader } from "../components/AppHeader";
import { SourceList } from "../components/SourceList";
import { LANDING_EXAMPLE } from "../lib/landing-example";

// 읽는 사람은 청년수당에 선정된 참여자다. 홍보 문구 없이, 참여자가 쓰는 말로 사실만 적는다 (SPEC "소개 페이지").
const ANSWERS = [
  "청년수당으로 결제할 수 있는 곳과 사용이 제한된 업종",
  "현금(계좌이체)으로 쓸 때 내야 하는 증빙",
  "활동기록서 같은 제출 서류",
  "참여 중 자격을 잃게 되는 경우",
];

const NOT_ANSWERS = [
  "내 결제가 실제로 인정되는지에 대한 최종 판단",
  "안내책자에 없는 내용",
  "개인별 지급 내역이나 심사 결과 조회",
];

export const metadata: Metadata = {
  title: "청년수당 상담 소개 | 청년몽땅정보통",
};

export default function LandingPage() {
  return (
    <div className="app landing">
      <AppHeader
        variant="landing"
        action={
          <Link className="header-link" href="/chat">
            상담 시작하기
          </Link>
        }
      />

      <main className="landing-main">
        <section className="landing-hero" aria-labelledby="landing-title">
          <div className="landing-intro">
            <h1 id="landing-title">청년수당을 어디에 써도 되는지, 안내책자에서 찾아 드려요</h1>
            <p>
              결제해도 되는지, 현금으로 써도 되는지, 서류는 어떻게 내는지 물어보세요. 답변마다 2026
              참여자 안내책자 몇 쪽에 근거가 있는지 함께 보여 드려요.
            </p>
            <Link className="start-link" href="/chat">
              상담 시작하기
            </Link>
          </div>

          <figure className="landing-example" aria-labelledby="landing-example-caption">
            <figcaption id="landing-example-caption">
              답변 예시: 쪽수를 누르면 책자 원문이 펼쳐져요
            </figcaption>
            <div className="message user">
              <p>{LANDING_EXAMPLE.question}</p>
            </div>
            <div className="message assistant">
              <div className="answer-content">
                <p>{LANDING_EXAMPLE.answer}</p>
              </div>
              <SourceList sources={LANDING_EXAMPLE.sources} />
            </div>
          </figure>
        </section>

        <div className="landing-scope">
          <section aria-labelledby="scope-answers">
            <h2 id="scope-answers">답하는 것</h2>
            <ul>
              {ANSWERS.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>
          <section aria-labelledby="scope-not-answers">
            <h2 id="scope-not-answers">답하지 못하는 것</h2>
            <ul>
              {NOT_ANSWERS.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            <p className="scope-note">최종 판단은 청년수당 담당 기관에 확인하세요.</p>
          </section>
        </div>

        <section className="landing-basis" aria-labelledby="landing-basis-title">
          <h2 id="landing-basis-title">답변의 근거</h2>
          <p>
            답변은 2026 청년수당 참여자 안내책자만 근거로 써요. 책자에서 근거를 찾지 못하면 찾지
            못했다고 알려 드려요. 질문은 답변을 만들기 위해 외부 AI 서비스(OpenAI)로 전송되니, 이름·연락처
            같은 개인정보는 입력하지 마세요.
          </p>
        </section>
      </main>
    </div>
  );
}
