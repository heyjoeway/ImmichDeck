import { DialogButton, FooterLegendProps, Focusable } from "@decky/ui";
import { ReactNode, useEffect, useRef } from "react";

const column = { display: "flex", flexDirection: "column", minHeight: 0 } as const;

/**
 * A full-screen page, whose margins keep it clear of Steam's own top and bottom bars. Put one
 * `Content` in it. Swap the content and keep the page: when Steam loses the control that had
 * focus along with everything around it, B leaves the page instead of calling `onBack`.
 */
export function Page({ title, onBack, backLabel, children }: {
  title: string; onBack?: () => void; backLabel?: string; children: ReactNode;
}) {
  return (
    <Focusable onCancelButton={onBack} onCancelActionDescription={backLabel}
      style={{ ...column, marginTop: 40, height: "calc(100% - 80px)", boxSizing: "border-box" }}>
      <h2 style={{ margin: 0, padding: "16px 2.8vw 8px" }}>{title}</h2>
      {children}
    </Focusable>
  );
}

/** The scrolling part of a page, and the buttons that stay below it. */
export function Content({ children, footer, info, ...controller }: {
  children: ReactNode; footer?: ReactNode; info?: ReactNode;
} & FooterLegendProps) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // The control that had focus went away with the last step, so give it to the first one here.
    const timer = setTimeout(() => {
      const element = ref.current;
      if (!element || element.contains(element.ownerDocument.activeElement)) return;
      const first = (part: string) => [...element.querySelectorAll<HTMLElement>(`${part} :is(input, button, [tabindex])`)]
        .filter((e) => !(e as HTMLButtonElement).disabled);
      (first(".immichdeck-body")[0] ?? first(".immichdeck-footer").pop())?.focus();
    });
    return () => clearTimeout(timer);
  }, []);
  return (
    <Focusable ref={ref} {...controller} style={{ ...column, flex: 1 }}>
      <Focusable className="immichdeck-body" style={{ flex: 1, minHeight: 0, overflowY: "auto", padding: "4px 2.8vw 16px" }}>{children}</Focusable>
      {footer && (
        <div className="immichdeck-footer" style={{ padding: "8px 2.8vw 12px" }}>
          {info && <div style={{ marginBottom: 8 }}>{info}</div>}
          <Buttons>{footer}</Buttons>
        </div>
      )}
    </Focusable>
  );
}

/** Buttons side by side, sharing the full width. */
export const Buttons = ({ children }: { children: ReactNode }) =>
  <Focusable flow-children="row" style={{ display: "flex", gap: 8 }}>{children}</Focusable>;

export const Button = ({ children, onClick, disabled }: { children: ReactNode; onClick: () => void; disabled?: boolean }) =>
  <DialogButton style={{ flex: "1 1 0", minWidth: 0 }} disabled={disabled} onClick={onClick}>{children}</DialogButton>;

export const Problem = ({ children }: { children: ReactNode }) =>
  children ? <div style={{ color: "#ff6d5a", margin: "8px 0" }}>{children}</div> : null;

export const Note = ({ children }: { children: ReactNode }) =>
  <div style={{ opacity: 0.8, margin: "0 0 12px", lineHeight: 1.4 }}>{children}</div>;
