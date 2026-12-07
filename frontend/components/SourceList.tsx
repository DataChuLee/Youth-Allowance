"use client";

import { useId, useState } from "react";

import { groupSourcesByPage } from "../lib/sources";
import type { Source } from "../lib/types";

/** 답변 근거를 쪽수 탭으로 보여 준다. 한 번에 한 쪽만 펼친다. */
export function SourceList({ sources }: { sources: Source[] }) {
  const [openKey, setOpenKey] = useState<string | null>(null);
  const panelId = useId();
  const groups = groupSourcesByPage(sources);

  if (groups.length === 0) return null;

  const openGroup = groups.find((group) => group.key === openKey);

  return (
    <div className="sources">
      <div className="source-tabs">
        {groups.map((group) => {
          const isOpen = group.key === openKey;
          return (
            <button
              aria-controls={isOpen ? panelId : undefined}
              aria-expanded={isOpen}
              // shortcut: 탭에는 쪽수만 쓴다(근거 책자가 하나). 책자가 둘 이상이 되면 이름을 함께 표시
              aria-label={`${group.page}쪽 근거 보기`}
              className="source-tab"
              key={group.key}
              onClick={() => setOpenKey(isOpen ? null : group.key)}
              type="button"
            >
              {group.page}쪽
            </button>
          );
        })}
      </div>
      {openGroup ? (
        <div className="source-panel" id={panelId}>
          <p className="source-panel-title">
            {openGroup.title} {openGroup.page}쪽
          </p>
          {openGroup.excerpts.map((excerpt, index) => (
            <blockquote className="source-quote" key={index}>
              {excerpt}
            </blockquote>
          ))}
        </div>
      ) : null}
    </div>
  );
}
