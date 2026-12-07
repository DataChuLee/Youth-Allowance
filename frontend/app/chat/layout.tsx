import type { Metadata } from "next";
import type { ReactNode } from "react";

// 상담 페이지는 클라이언트 컴포넌트라 metadata를 여기서 정한다
export const metadata: Metadata = {
  title: "청년수당 상담 | 청년몽땅정보통",
};

export default function ChatLayout({ children }: { children: ReactNode }) {
  return children;
}
