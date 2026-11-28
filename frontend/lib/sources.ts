import type { Source } from "./types";

export type PageSourceGroup = {
  key: string;
  title: string;
  page: number;
  excerpts: string[];
};

/**
 * 같은 책자·같은 쪽의 근거를 탭 하나로 묶는다.
 * 검색이 한 쪽에서 여러 조각을 가져오면 "p.13"이 여러 줄 반복되던 문제를 막는다.
 * 순서는 처음 나온 순서(검색 관련도 순)를 따르고, 같은 인용문은 한 번만 남긴다.
 */
export function groupSourcesByPage(sources: Source[]): PageSourceGroup[] {
  const groups = new Map<string, PageSourceGroup>();

  for (const source of sources) {
    const key = `${source.title}|${source.page}`;
    const group = groups.get(key) ?? { key, title: source.title, page: source.page, excerpts: [] };
    if (!group.excerpts.includes(source.excerpt)) group.excerpts.push(source.excerpt);
    groups.set(key, group);
  }

  return [...groups.values()];
}
