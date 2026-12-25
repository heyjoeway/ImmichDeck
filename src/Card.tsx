import { Focusable } from "@decky/ui";
import { CSSProperties, ReactNode } from "react";
import { FaCheckCircle, FaRegCircle } from "react-icons/fa";

export const cardStyle = (picked: boolean): CSSProperties => ({
  background: "#23262e", borderRadius: 4, overflow: "hidden", outline: picked ? "3px solid #1a9fff" : "none",
});

/** Something to pick, with a title and a line or two about it. */
export function Card({ title, picked, onPick, children }: { title: string; picked: boolean; onPick: () => void; children: ReactNode }) {
  const Icon = picked ? FaCheckCircle : FaRegCircle;
  return (
    <Focusable onActivate={onPick} onOKActionDescription="Select"
      style={{ ...cardStyle(picked), display: "flex", alignItems: "center", gap: 12, padding: "12px 14px" }}>
      <Icon size={20} color={picked ? "#1a9fff" : "#8b929a"} style={{ flexShrink: 0 }} />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 16, overflowWrap: "anywhere" }}>{title}</div>
        <div style={{ fontSize: 12, opacity: 0.7, lineHeight: 1.4, marginTop: 2 }}>{children}</div>
      </div>
    </Focusable>
  );
}
