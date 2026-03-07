import type { DocType } from "../types";

type Props = {
  docType: DocType;
  setDocType: (next: DocType) => void;
  onlyWithHitl: boolean;
  setOnlyWithHitl: (next: boolean) => void;
  onlyWithoutHitl: boolean;
  setOnlyWithoutHitl: (next: boolean) => void;
};

export function ReviewFilters(props: Props) {
  return (
    <section style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap", marginBottom: 16 }}>
      <label>
        Doc Type:
        <select value={props.docType} onChange={(e) => props.setDocType(e.target.value as DocType)} style={{ marginLeft: 8 }}>
          <option value="all">All</option>
          <option value="question_paper">Question Paper</option>
          <option value="mark_scheme">Mark Scheme</option>
        </select>
      </label>
      <label>
        <input
          type="checkbox"
          checked={props.onlyWithHitl}
          onChange={(e) => props.setOnlyWithHitl(e.target.checked)}
        />
        {" "}
        Only with HITL
      </label>
      <label>
        <input
          type="checkbox"
          checked={props.onlyWithoutHitl}
          onChange={(e) => props.setOnlyWithoutHitl(e.target.checked)}
        />
        {" "}
        Only without HITL
      </label>
    </section>
  );
}

