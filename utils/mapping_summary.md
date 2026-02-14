| Internal Model Field                  | DB Model Column                    |
| ------------------------------------- | ---------------------------------- |
| ExtractedQuestion.question_number     | Question.questionnumber            |
| ExtractedQuestion.sub_question_number | Question.subquestionnumber         |
| ExtractedQuestion.question_text       | Question.questiontext              |
| ExtractedQuestion.page_numbers        | Question.pagenumbers (stringified) |
| ExtractedQuestion.marks               | Question.marks                     |
| ExtractedQuestion.total_marks         | Question.totalmarks                |
| ExtractedQuestion.category            | Question.category                  |
| ExtractedQuestion.subcategory         | Question.subcategory               |
| ExtractedQuestion.difficulty_level    | Question.difficultylevel           |
| tags                                  | Many-to-many Tag via questiontags  |
