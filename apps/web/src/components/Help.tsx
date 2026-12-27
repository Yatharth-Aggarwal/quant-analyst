import { useId, type CSSProperties } from "react";
import { GLOSSARY } from "@/lib/glossary";

/**
 * A small "?" that explains a word. Uses the browser's own popover: works with mouse, touch and keyboard, closes with Esc
 * or a tap outside, and needs no script. Only <span>s inside, so it may sit in a <p>, <th> or <dt>.
 */
export default function Help({ k }: { k: string | undefined }) {
  const id = `h${useId().replace(/\W/g, "")}`;
  const e = k ? GLOSSARY[k] : undefined;
  if (!e) return null;
  return (
    <span className="help" style={{ "--help-anchor": `--${id}` } as CSSProperties}>
      <button type="button" className="help-mark" popoverTarget={id} title={e.s} aria-label={`What is this? ${e.t}`}>
        ?
      </button>
      <span id={id} popover="auto" role="note" className="help-tip">
        <span className="help-title">{e.t}</span>
        <span className="help-line">{e.s}</span>
        {e.more?.map((m) => (
          <span key={m} className="help-line help-more">
            {m}
          </span>
        ))}
      </span>
    </span>
  );
}
