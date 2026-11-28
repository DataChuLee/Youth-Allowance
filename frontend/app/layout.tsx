import type { ReactNode } from "react";

import "./globals.css";

export const metadata = {
  title: "청년수당 상담 | 청년몽땅정보통",
  description: "서울시 청년수당 참여자 안내책자를 근거로 답하는 상담 서비스입니다.",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#FFFFFF",
};

// 서울시 청년몽땅정보통과 같은 Pretendard. 한글 사용 글자만 내려받는 dynamic subset을 쓴다.
const PRETENDARD_CSS =
  "https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css";

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="ko">
      <head>
        <link crossOrigin="anonymous" href={PRETENDARD_CSS} rel="stylesheet" />
      </head>
      <body>{children}</body>
    </html>
  );
}
