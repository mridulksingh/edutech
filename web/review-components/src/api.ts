import type {
  DocType,
  ExamSummary,
  HitlRow,
  QuestionGroup,
  ReviewItem,
} from "./types";

export class ReviewApiClient {
  constructor(private readonly baseUrl: string) {}

  private async get<T>(path: string, params?: Record<string, string | number | boolean | undefined>): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`);
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v === undefined || v === null) return;
      url.searchParams.set(k, String(v));
    });
    const res = await fetch(url.toString());
    if (!res.ok) throw new Error(`GET ${path} failed: ${res.status}`);
    return (await res.json()) as T;
  }

  private async patch<T>(path: string, body: unknown): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`PATCH ${path} failed: ${res.status}`);
    return (await res.json()) as T;
  }

  private async post<T>(path: string, body?: unknown): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) throw new Error(`POST ${path} failed: ${res.status}`);
    return (await res.json()) as T;
  }

  private async del<T>(path: string): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, { method: "DELETE" });
    if (!res.ok) throw new Error(`DELETE ${path} failed: ${res.status}`);
    return (await res.json()) as T;
  }

  listExams(docType: DocType): Promise<ExamSummary[]> {
    return this.get("/api/exams", { doc_type: docType });
  }

  listReviewItems(examId: number, docType: DocType, withHitlOnly: boolean, withoutHitlOnly: boolean): Promise<ReviewItem[]> {
    return this.get("/api/review-items", {
      exam_id: examId,
      doc_type: docType,
      only_with_hitl: withHitlOnly,
      only_without_hitl: withoutHitlOnly,
    });
  }

  getQuestionGroup(examId: number, questionNumber: number): Promise<QuestionGroup> {
    return this.get(`/api/question-groups/${examId}/${questionNumber}`);
  }

  patchQuestion(questionId: number, questiontext: string): Promise<Record<string, unknown>> {
    return this.patch(`/api/questions/${questionId}`, { questiontext });
  }

  patchAnswer(answerId: number, answertext: string, extrainformation: string): Promise<Record<string, unknown>> {
    return this.patch(`/api/answers/${answerId}`, { answertext, extrainformation });
  }

  keepImage(imageId: number): Promise<Record<string, unknown>> {
    return this.post(`/api/images/${imageId}/keep`);
  }

  removeImage(imageId: number): Promise<Record<string, unknown>> {
    return this.post(`/api/images/${imageId}/remove`);
  }

  replaceImage(imageId: number, imagepath: string): Promise<Record<string, unknown>> {
    return this.post(`/api/images/${imageId}/replace`, { imagepath });
  }

  updateTableRows(tableId: number, rows: string[][]): Promise<Record<string, unknown>> {
    return this.post(`/api/tables/${tableId}/rows`, { rows });
  }

  deleteTable(tableId: number): Promise<Record<string, unknown>> {
    return this.del(`/api/tables/${tableId}`);
  }

  listHitl(questionId: number): Promise<HitlRow[]> {
    return this.get("/api/hitl", { question_id: questionId });
  }

  createHitl(body: Record<string, unknown>): Promise<HitlRow> {
    return this.post("/api/hitl", body);
  }

  patchHitlStatus(reviewId: number, status: "pending" | "resolved" | "rejected", resolution_note: string): Promise<HitlRow> {
    return this.patch(`/api/hitl/${reviewId}/status`, { status, resolution_note });
  }
}

