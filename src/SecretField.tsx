import { TextField } from "@decky/ui";

/** A text field that hides what's typed. Steam's own option for that stopped working, so this uses CSS too. */
export function SecretField({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <div className="immichdeck-secret">
      <style>{".immichdeck-secret input { -webkit-text-security: disc !important; }"}</style>
      <TextField label={label} bIsPassword value={value} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}
