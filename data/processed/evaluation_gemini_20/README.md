# Evaluation on 20 synthetic prescription notes

**All data in this folder is synthetic.** The 20 prescription notes, and the patient names, ages and profiles attached to them, were made up with Gemini for this evaluation. None of it comes from a real patient or a real medical record.

- `eval_results.tsv`: one row per note: the English note, the Amazon Translate output, the back-translation and the scores.
- `doctor_summary.md` and `doctor_summary.json`: the same results as a review summary (PASS, REVIEW or HOLD per note).

The drug-name check in this evaluation is a simple text check, separate from the live system's Comprehend Medical check, and it can flag ordinary words: in note `02` it flagged "Instill", which is a verb.
