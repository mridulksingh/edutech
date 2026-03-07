import { useMemo, useState } from "react";

type Props = {
  label: string;
  value: string;
  onChange: (next: string) => void;
  onSave: () => Promise<void> | void;
  rows?: number;
};

function renderMathPreview(input: string): string {
  return input;
}

export function HybridTextEditor({ label, value, onChange, onSave, rows = 8 }: Props) {
  const [preview, setPreview] = useState(false);
  const rendered = useMemo(() => renderMathPreview(value), [value]);

  return (
    <section style={{ border: "1px solid #ddd", borderRadius: 8, padding: 12, marginBottom: 12 }}>
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
        <strong>{label}</strong>
        <div style={{ display: "flex", gap: 8 }}>
          <button onClick={() => setPreview((x) => !x)}>{preview ? "Edit" : "Preview"}</button>
          <button onClick={() => void onSave()}>Save</button>
        </div>
      </div>
      {preview ? (
        <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}>
          {rendered}
        </pre>
      ) : (
        <textarea
          value={value}
          rows={rows}
          onChange={(e) => onChange(e.target.value)}
          style={{ width: "100%", fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace" }}
        />
      )}
    </section>
  );
}

