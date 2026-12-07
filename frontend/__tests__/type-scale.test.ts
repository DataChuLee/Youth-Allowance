import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "vitest";

// 글자 크기는 4단계만 쓴다 (SPEC "후속 다듬기"). 0.5px 차이 같은 구분되지 않는 크기를 막는다.
const SCALE_NAMES = ["meta", "small", "body", "lead"];

test("globals.css uses only the four type-scale sizes", () => {
  const css = readFileSync(resolve(__dirname, "../app/globals.css"), "utf-8");
  const defined = [...css.matchAll(/--text-([a-z]+):\s*([\d.]+)px/g)];
  const rawFontSizes = [...css.matchAll(/font-size:\s*([^;]+);/g)].map((match) => match[1].trim());

  expect(defined.map((match) => match[1]).sort()).toEqual([...SCALE_NAMES].sort());
  expect(defined.map((match) => Number(match[2])).sort((a, b) => a - b)).toEqual([13, 15, 16, 18]);
  for (const value of rawFontSizes) {
    expect(value).toMatch(new RegExp(`^var\\(--text-(${SCALE_NAMES.join("|")})\\)$`));
  }
  // font 단축 속성은 크기를 몰래 바꿀 수 있다 (font: inherit만 허용)
  for (const match of css.matchAll(/(?<![-\w])font:\s*([^;]+);/g)) {
    expect(match[1].trim()).toBe("inherit");
  }
});
