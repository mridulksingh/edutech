import { useEffect, useMemo, useState } from "react";
import {
  type DocType,
  type ExamSummary,
  type QuestionGroup,
  type ReviewItem,
  ReviewApiClient,
  ReviewFilters,
  ReviewSurface,
} from "@edtech/review-components";

const api = new ReviewApiClient("http://127.0.0.1:8000");

export function App() {
  const [docType, setDocType] = useState<DocType>("all");
  const [onlyWithHitl, setOnlyWithHitl] = useState(false);
  const [onlyWithoutHitl, setOnlyWithoutHitl] = useState(false);

  const [exams, setExams] = useState<ExamSummary[]>([]);
  const [selectedExamId, setSelectedExamId] = useState<number | null>(null);
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [selectedItem, setSelectedItem] = useState<ReviewItem | null>(null);
  const [group, setGroup] = useState<QuestionGroup | null>(null);
  const [showPdf, setShowPdf] = useState(false);
  const [pdfPath, setPdfPath] = useState("");

  useEffect(() => {
    api.listExams(docType).then(setExams).catch((e) => window.alert(String(e)));
  }, [docType]);

  useEffect(() => {
    if (!selectedExamId) return;
    api.listReviewItems(selectedExamId, docType, onlyWithHitl, onlyWithoutHitl).then(setItems).catch((e) => window.alert(String(e)));
  }, [selectedExamId, docType, onlyWithHitl, onlyWithoutHitl]);

  useEffect(() => {
    if (!selectedItem) return;
    api
      .getQuestionGroup(selectedItem.examid, selectedItem.questionnumber)
      .then(setGroup)
      .catch((e) => window.alert(String(e)));
  }, [selectedItem]);

  const examLabel = useMemo(
    () =>
      exams.find((e) => e.examid === selectedExamId)
        ? `${exams.find((e) => e.examid === selectedExamId)!.examboard || ""} ${exams.find((e) => e.examid === selectedExamId)!.subject || ""}`
        : "",
    [exams, selectedExamId]
  );

  return (
    <main className="container">
      <header className="topbar">
        <h1>HITL Review</h1>
        <button onClick={() => setShowPdf((v) => !v)}>{showPdf ? "Hide PDF" : "Show PDF"}</button>
      </header>

      <ReviewFilters
        docType={docType}
        setDocType={setDocType}
        onlyWithHitl={onlyWithHitl}
        setOnlyWithHitl={setOnlyWithHitl}
        onlyWithoutHitl={onlyWithoutHitl}
        setOnlyWithoutHitl={setOnlyWithoutHitl}
      />

      <section className="toolbar">
        <label>
          Exam:
          <select
            value={selectedExamId ?? ""}
            onChange={(e) => setSelectedExamId(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Select exam</option>
            {exams.map((e) => (
              <option key={e.examid} value={e.examid}>
                {e.examid} | {e.examboard || "-"} | {e.subject || "-"} | {e.papernumber || "-"} | {e.examyear || "-"}
              </option>
            ))}
          </select>
        </label>

        <label>
          PDF Path:
          <input
            value={pdfPath}
            onChange={(e) => setPdfPath(e.target.value)}
            placeholder="Local file path for cross-check"
          />
        </label>
        <button onClick={() => pdfPath && window.open(`file:///${pdfPath.replace(/\\/g, "/")}`)}>Open PDF</button>
      </section>

      <section className="layout">
        <aside className="leftpanel">
          <h3>Queue {examLabel ? `- ${examLabel}` : ""}</h3>
          {items.map((item) => (
            <button key={`${item.examid}-${item.questionnumber}`} className="queueItem" onClick={() => setSelectedItem(item)}>
              <div>Q{item.questionnumber}</div>
              <small>
                sub:{item.subquestion_count} ans:{item.answer_count} hitl:{item.hitl_count}
              </small>
            </button>
          ))}
        </aside>

        <section className="mainpanel">
          {!group && <p>Select a queue item to begin review.</p>}
          {group && <ReviewSurface api={api} group={group} />}
        </section>

        {showPdf && (
          <aside className="rightpanel">
            <h3>PDF Cross-check</h3>
            {pdfPath ? (
              <iframe title="pdf-view" src={`file:///${pdfPath.replace(/\\/g, "/")}`} className="pdfFrame" />
            ) : (
              <p>Set a local PDF path.</p>
            )}
          </aside>
        )}
      </section>
    </main>
  );
}

