import Link from "next/link";
import type { ReactNode } from "react";

/**
 * 로고 | 서비스 이름 + 근거 기준.
 * - 상담 화면(variant "chat"): 서비스 이름이 h1, 로고 이미지만 소개(/)로 가는 링크
 * - 소개 페이지(variant "landing"): 본문 제목이 h1이므로 서비스 이름은 문단, 로고는 링크가 아니다
 */
export function AppHeader({
  variant,
  action,
}: {
  variant: "landing" | "chat";
  action?: ReactNode;
}) {
  const isLanding = variant === "landing";
  const Title = isLanding ? "p" : "h1";
  const logo = (
    <img
      alt={isLanding ? "청년몽땅정보통" : "청년몽땅정보통 소개로"}
      className="brand-wordmark"
      height="47"
      src="/logo-wordmark.png"
      width="195"
    />
  );

  return (
    <header className="app-header">
      <div className="app-header-inner">
        {isLanding ? (
          logo
        ) : (
          <Link className="brand-link" href="/">
            {logo}
          </Link>
        )}
        <div className="app-title">
          <Title className="app-name">청년수당 상담</Title>
          <p>2026 참여자 안내책자 기준</p>
        </div>
        {action ? <div className="app-header-action">{action}</div> : null}
      </div>
    </header>
  );
}
