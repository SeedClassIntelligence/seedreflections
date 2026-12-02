import React from "react";

interface DiffViewerProps {
  diff: string;
}

export const DiffViewer: React.FC<DiffViewerProps> = ({ diff }) => {
  const lines = (diff || "").split("\n");
  if (!diff.trim()) {
    return <div className="banner-info">No line changes detected.</div>;
  }
  return (
    <div className="diff-block" role="region" aria-label="Unified revision diff">
      {lines.map((line, idx) => {
        let cls = "diff-line";
        if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-add";
        else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-del";
        else if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")) cls += " diff-hunk";
        return (
          <span key={idx} className={cls}>
            {line || " "}
          </span>
        );
      })}
    </div>
  );
};
