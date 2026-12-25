import { Focusable } from "@decky/ui";
import { ReactNode } from "react";

/** A full-screen page. The margins keep it clear of Steam's own top and bottom bars. */
export function Page({ title, onCancel, children }: { title: string; onCancel?: () => void; children: ReactNode }) {
  return (
    <Focusable onCancelButton={onCancel}
      style={{ marginTop: 40, height: "calc(100% - 80px)", overflowY: "auto", padding: "16px 2.8vw 24px", boxSizing: "border-box" }}>
      <h2 style={{ margin: "0 0 12px" }}>{title}</h2>
      {children}
    </Focusable>
  );
}

export const Problem = ({ children }: { children: ReactNode }) =>
  children ? <div style={{ color: "#ff6d5a", margin: "8px 0" }}>{children}</div> : null;

export const Note = ({ children }: { children: ReactNode }) =>
  <div style={{ opacity: 0.8, margin: "0 0 12px", lineHeight: 1.4 }}>{children}</div>;
