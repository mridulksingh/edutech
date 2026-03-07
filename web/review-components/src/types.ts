export type DocType = "all" | "question_paper" | "mark_scheme";

export interface ExamSummary {
  examid: number;
  examboard: string | null;
  subject: string | null;
  qualificationlevel: string | null;
  tier: string | null;
  papernumber: string | null;
  exammonth: string | null;
  examyear: number | null;
  question_count: number;
  answer_count: number;
  mark_scheme_count: number;
  hitl_count: number;
}

export interface ReviewItem {
  examid: number;
  questionnumber: number;
  question_ids: number[];
  subquestion_count: number;
  answer_count: number;
  mark_scheme_count: number;
  hitl_count: number;
  unresolved_hitl_count: number;
  pages: string[];
}

export interface AnswerModel {
  answerid: number;
  answertext: string;
  extrainformation: string | null;
  mark: number;
  ao: string;
  specref: string;
}

export interface MarkingSchemeLevel {
  level: number;
  descriptor: string | null;
  marksrange: string | null;
}

export interface MarkingSchemeModel {
  markingschemeid: number;
  indicativecontent: string | null;
  levels: MarkingSchemeLevel[];
}

export interface QuestionImageModel {
  imageid: number;
  page: number | null;
  imagepath: string | null;
}

export interface QuestionTableModel {
  tableid: number;
  page: number | null;
  tableindex: number | null;
  rows: Array<Record<string, unknown>>;
}

export interface QuestionModel {
  questionid: number;
  questionnumber: number | null;
  subquestionnumber: number | null;
  questiontext: string | null;
  pagenumbers: string | null;
  marks: number | null;
  totalmarks: number | null;
  category: string | null;
  subcategory: string | null;
  difficultylevel: string | null;
  answers: AnswerModel[];
  marking_scheme: MarkingSchemeModel | null;
  images: QuestionImageModel[];
  tables: QuestionTableModel[];
}

export interface QuestionGroup {
  examid: number;
  questionnumber: number;
  questions: QuestionModel[];
}

export interface HitlRow {
  reviewid: number;
  examid: number | null;
  questionid: number | null;
  sourcepdf: string | null;
  pagefrom: number | null;
  pageto: number | null;
  reviewtype: string;
  status: "pending" | "resolved" | "rejected";
  reason: string;
  proposeddata: Record<string, unknown> | null;
  resolveddata: Record<string, unknown> | null;
}

