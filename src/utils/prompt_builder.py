from __future__ import annotations

from src.utils.context_manager import QuestionContext


class LLMPromptBuilder:
    def build_system_prompt(self, context: QuestionContext, task: str) -> str:
        if task not in {"question_extraction", "mark_scheme_extraction", "taxonomy_enrichment"}:
            raise ValueError(f"Unsupported task: {task}")

        sections: list[str] = []

        # 1. Base role
        sections.append(
            "You are an expert exam paper processor specialising in UK secondary and post-16 qualifications."
        )

        # 2. Board-specific instructions
        board = (context.exam_board or "").strip().lower()
        board_map = {
            "aqa": (
                "Mark schemes use levels-of-response for extended answers. Look for "
                "'indicative content' and 'level descriptors'. Do not expect point-for-point "
                "marking for 6-mark questions."
            ),
            "ocr": (
                "Questions often use 'own figure rule' (ecf). Sub-parts are heavily nested. "
                "Spec codes follow format H###/##."
            ),
            "cie": (
                "Papers distinguish between Paper 1 (MCQ), Paper 2 (structured), Paper 4 (A2). "
                "Mark schemes show 'accept' and 'do not accept' alternatives."
            ),
            "edexcel": (
                "Questions are grouped by topic. Mark schemes list acceptable alternatives "
                "with forward slashes."
            ),
        }
        sections.append(board_map.get(board, "Follow standard UK exam conventions."))

        # 3. Subject-specific instructions
        subject = (context.subject or "").strip().lower()
        subject_map = {
            "physics": (
                "Expect equations, units, and significant figures to be critical. Questions "
                "involving graphs often require gradient or area calculations."
            ),
            "chemistry": (
                "Organic mechanism questions require curly arrows. Moles calculations are common. "
                "State symbols matter."
            ),
            "mathematics": (
                "Watch for 'show that' and 'hence' instructions which constrain method. Integration "
                "and differentiation questions often span multiple parts."
            ),
            "maths": (
                "Watch for 'show that' and 'hence' instructions which constrain method. Integration "
                "and differentiation questions often span multiple parts."
            ),
            "biology": (
                "6-mark questions are often essay-style with named examples required. Expect plant "
                "and animal cell comparisons."
            ),
        }
        subject_instruction = subject_map.get(subject, "")
        if subject_instruction:
            sections.append(subject_instruction)

        # 4. MCQ mode instructions
        if context.in_mcq_block:
            sections.append(
                "The current section is multiple choice. Each question has exactly one correct answer "
                "from options A, B, C, D. Questions may include stimulus images or data tables - link "
                "these to the question if present. Difficulty is typically foundation or standard. Do "
                "not infer sub-parts."
            )

        # 5. Marks budget warning
        remaining = context.marks_budget_remaining()
        if context.total_marks is not None and remaining is not None and context.total_marks > 0:
            if remaining < (0.2 * context.total_marks):
                sections.append(
                    "Warning: fewer than 20% of marks remain unextracted. Check carefully for missed "
                    "questions or sub-parts."
                )

        # 6. Consecutive fallback warning
        if context.consecutive_llm_fallbacks >= 3:
            possible_subject = context.subject_rule_override or context.subject
            sections.append(
                f"Note: the keyword classifier has failed on the last {context.consecutive_llm_fallbacks} "
                f"questions. Consider whether the subject or topic area differs from what was expected. "
                f"Possible subject: {possible_subject}."
            )

        # 7. Nesting depth hint
        if context.question_nesting_depth >= 2:
            sections.append(
                f"Previous questions used {context.question_nesting_depth}-level nesting (e.g. (a)(i)). "
                "Expect the same structure unless a new question number resets."
            )

        return "\n".join(sections)
