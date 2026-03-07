import { useEffect, useState } from "react";

import type { HitlRow, QuestionGroup, QuestionTableModel } from "../types";
import { HybridTextEditor } from "./HybridTextEditor";
import type { ReviewApiClient } from "../api";

type Props = {
  api: ReviewApiClient;
  group: QuestionGroup;
};

function normalizeRows(rows: Array<Record<string, unknown>>): string[][] {
  return rows.map((row) => {
    const cells = row["cells"];
    if (Array.isArray(cells)) return cells.map((x) => String(x));
    return [JSON.stringify(row)];
  });
}

export function ReviewSurface({ api, group }: Props) {
  const [hitlByQuestion, setHitlByQuestion] = useState<Record<number, HitlRow[]>>({});

  useEffect(() => {
    async function loadHitl() {
      const entries: Array<[number, HitlRow[]]> = [];
      for (const q of group.questions) {
        const rows = await api.listHitl(q.questionid);
        entries.push([q.questionid, rows]);
      }
      setHitlByQuestion(Object.fromEntries(entries));
    }
    void loadHitl();
  }, [api, group]);

  return (
    <section>
      {group.questions.map((q) => {
        const sub = q.subquestionnumber ? String.fromCharCode(96 + q.subquestionnumber) : "";
        return (
          <article key={q.questionid} style={{ border: "1px solid #e2e2e2", borderRadius: 10, padding: 16, marginBottom: 14 }}>
            <h3 style={{ marginTop: 0 }}>
              Q{q.questionnumber}
              {sub} (id {q.questionid})
            </h3>

            <HybridTextEditor
              label="Question Text"
              value={q.questiontext || ""}
              onChange={(next) => {
                q.questiontext = next;
              }}
              onSave={async () => {
                await api.patchQuestion(q.questionid, q.questiontext || "");
              }}
              rows={10}
            />

            <div>
              <h4>Answers</h4>
              {q.answers.map((a) => (
                <HybridTextEditor
                  key={a.answerid}
                  label={`Answer ${a.answerid}`}
                  value={a.answertext}
                  onChange={(next) => {
                    a.answertext = next;
                  }}
                  onSave={async () => {
                    await api.patchAnswer(a.answerid, a.answertext, a.extrainformation || "");
                  }}
                  rows={7}
                />
              ))}
            </div>

            <div>
              <h4>Images</h4>
              {q.images.length === 0 && <p>No images linked.</p>}
              {q.images.map((img) => (
                <div key={img.imageid} style={{ display: "grid", gridTemplateColumns: "1fr auto auto auto", gap: 8, alignItems: "center", marginBottom: 8 }}>
                  <div>
                    <div>Image {img.imageid}</div>
                    <small>{img.imagepath || "No path"}</small>
                  </div>
                  <button onClick={() => void api.keepImage(img.imageid)}>Keep</button>
                  <button onClick={() => void api.removeImage(img.imageid)}>Remove</button>
                  <button
                    onClick={() => {
                      const p = window.prompt("Replacement image path", img.imagepath || "");
                      if (!p) return;
                      void api.replaceImage(img.imageid, p);
                    }}
                  >
                    Replace
                  </button>
                </div>
              ))}
            </div>

            <div>
              <h4>Tables</h4>
              {q.tables.length === 0 && <p>No tables linked.</p>}
              {q.tables.map((t) => (
                <TableEditor key={t.tableid} table={t} api={api} />
              ))}
            </div>

            <div>
              <h4>HITL</h4>
              {(hitlByQuestion[q.questionid] || []).map((r) => (
                <div key={r.reviewid} style={{ borderTop: "1px dashed #ddd", paddingTop: 8, marginTop: 8 }}>
                  <strong>#{r.reviewid}</strong> [{r.status}] {r.reviewtype}
                  <div>{r.reason}</div>
                </div>
              ))}
            </div>
          </article>
        );
      })}
    </section>
  );
}

function TableEditor({ table, api }: { table: QuestionTableModel; api: ReviewApiClient }) {
  const [rows, setRows] = useState<string[][]>(() => normalizeRows(table.rows));

  return (
    <div style={{ border: "1px solid #ddd", borderRadius: 8, padding: 10, marginBottom: 12 }}>
      <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
        <strong>
          Table {table.tableid} (page {table.page ?? "?"})
        </strong>
        <div style={{ display: "flex", gap: 8 }}>
          <button onClick={() => setRows((r) => [...r, [""]])}>Add Row</button>
          <button onClick={() => void api.updateTableRows(table.tableid, rows)}>Save Rows</button>
          <button onClick={() => void api.deleteTable(table.tableid)}>Remove Table</button>
        </div>
      </div>
      {rows.map((row, rIndex) => (
        <div key={`${table.tableid}-${rIndex}`} style={{ display: "flex", gap: 6, marginBottom: 6 }}>
          {row.map((cell, cIndex) => (
            <input
              key={`${table.tableid}-${rIndex}-${cIndex}`}
              value={cell}
              onChange={(e) =>
                setRows((prev) =>
                  prev.map((rr, ri) =>
                    ri === rIndex ? rr.map((cc, ci) => (ci === cIndex ? e.target.value : cc)) : rr
                  )
                )
              }
              style={{ flex: 1 }}
            />
          ))}
          <button onClick={() => setRows((prev) => prev.filter((_, i) => i !== rIndex))}>Remove Row</button>
        </div>
      ))}
    </div>
  );
}

