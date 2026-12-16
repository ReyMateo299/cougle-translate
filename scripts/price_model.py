"""Price model behind docs/price-estimates.md. Pure arithmetic: no AWS calls, no credentials.

Run:  python3 scripts/price_model.py

Every input is either a price (looked up in the AWS Price List API on Dec 15, 2026,
us-east-1 on-demand), a number measured in the Dec 15 rehearsal, or an ASSUMPTION. Change an
input here and the printed totals change; copy the new figures into the document.
"""

from __future__ import annotations

# ---- prices (us-east-1, on-demand) --------------------------------------------------------------
G5_HOURLY = 1.408  # SageMaker hosting, ml.g5.xlarge (the rehearsal instance)
G6_HOURLY = 1.1267  # SageMaker hosting, ml.g6.xlarge (cheaper, but had no capacity on Dec 15)
TRANSLATE_PER_CHAR = 0.000015  # $15 per million characters
# Comprehend Medical DetectEntities-Sync: $0.01 per 100-character unit for the first 1M units a month
# (AWS Price List API, Dec 15, 2026). Cheaper tiers start above 1M units a month; at 50 hospitals we use
# about 375,000 units a month, so the first tier applies (ASSUMPTION: tiers are counted monthly).
NER_PER_UNIT = 0.01
NER_UNIT_CHARS = 100
LAMBDA_PER_REQUEST = 0.0000002
LAMBDA_PER_GB_SECOND = 0.0000166667
HTTP_API_PER_REQUEST = 0.000001
DDB_PER_WRITE_UNIT = 0.000000625
CLOUDWATCH_PER_MONTH = 28.0  # up to ~100 custom metrics at $0.30 plus about 1 paid alarm (docs/monitoring.md)

HOURS_PER_YEAR = 8760

# ---- the note -----------------------------------------------------------------------------------
WORDS_PER_NOTE = 500  # ASSUMPTION
CHARS_PER_NOTE = 3000  # ASSUMPTION: 6 characters a word, spaces included
WORDS_PER_SENTENCE = 16.5  # data/README.md: median of the EMEA test set
SENTENCES_PER_NOTE = round(WORDS_PER_NOTE / WORDS_PER_SENTENCE)

# ---- measured in the Dec 15 rehearsal (small sample, ml.g5.xlarge) -------------------------------
JUDGE_SECONDS_P50 = 0.266  # /judge time per sentence
FLAG_RATE = 2 / 21  # fresh sentences sent to human review

# ---- reviewer cost per note (ASSUMPTION; docs/price-estimates.md explains the range) ------------
REVIEW_PER_NOTE_LOW = 2.50  # about 5 minutes at $30 an hour
REVIEW_PER_NOTE_HIGH = 7.50  # about 47 words at $0.15 a word

# ---- full human translation, for comparison (published vendor rates, indicative) -----------------
HUMAN_PER_WORD_LOW, HUMAN_PER_WORD_HIGH = 0.08, 0.15


def variable_cost_per_note() -> float:
    """Pay-per-use AWS cost of one note: no GPU, no CloudWatch."""
    translate = CHARS_PER_NOTE * TRANSLATE_PER_CHAR
    ner = CHARS_PER_NOTE / NER_UNIT_CHARS * NER_PER_UNIT  # ASSUMPTION: no memory hits, so errs high
    lam = 15 * 0.5 * LAMBDA_PER_GB_SECOND + LAMBDA_PER_REQUEST  # ASSUMPTION: 15 s at 512 MB
    flagged = SENTENCES_PER_NOTE * FLAG_RATE
    ddb = flagged * 2 * DDB_PER_WRITE_UNIT
    other = HTTP_API_PER_REQUEST + 0.000005  # one API call and one S3 request-log PUT
    return translate + ner + lam + ddb + other


def scenario(name: str, notes_per_year: int, instances: int) -> None:
    gpu_hours_needed = notes_per_year * SENTENCES_PER_NOTE * JUDGE_SECONDS_P50 / 3600
    print(f"\n{name}: {notes_per_year:,} notes a year, {instances} GPU instance(s) running all year")
    print(f"  GPU work needed {gpu_hours_needed:,.0f} h; capacity {instances * HOURS_PER_YEAR:,} h "
          f"({gpu_hours_needed / (instances * HOURS_PER_YEAR):.2%} used)")
    for label, hourly in (("g5", G5_HOURLY), ("g6", G6_HOURLY)):
        gpu = instances * HOURS_PER_YEAR * hourly
        variable = notes_per_year * variable_cost_per_note()
        cloudwatch = CLOUDWATCH_PER_MONTH * 12
        total = gpu + variable + cloudwatch
        print(f"  {label}: GPU ${gpu:,.0f}  pay-per-use ${variable:,.0f}  CloudWatch ${cloudwatch:,.0f}"
              f"  => ${total:,.0f} a year, ${total / 12:,.0f} a month, ${total / notes_per_year:.2f} a note")
    print(f"  human review of flagged sentences: ${notes_per_year * REVIEW_PER_NOTE_LOW:,.0f}"
          f" to ${notes_per_year * REVIEW_PER_NOTE_HIGH:,.0f} a year")


def main() -> None:
    flagged = SENTENCES_PER_NOTE * FLAG_RATE
    print(f"A {WORDS_PER_NOTE}-word note is about {SENTENCES_PER_NOTE} sentences; "
          f"{flagged:.1f} go to review at a {FLAG_RATE:.1%} flag rate.")
    print(f"/judge time for one note: {SENTENCES_PER_NOTE * JUDGE_SECONDS_P50:.1f} s (p50)")
    print(f"Clinical NER (Comprehend Medical) for one note: ${CHARS_PER_NOTE / NER_UNIT_CHARS * NER_PER_UNIT:.2f}; "
          f"Translate: ${CHARS_PER_NOTE * TRANSLATE_PER_CHAR:.3f}")
    print(f"Pay-per-use AWS cost of one note (no GPU): ${variable_cost_per_note():.4f}")
    print(f"Full human translation of one note: ${WORDS_PER_NOTE * HUMAN_PER_WORD_LOW:.0f}"
          f" to ${WORDS_PER_NOTE * HUMAN_PER_WORD_HIGH:.0f}")

    print("\nA. What we actually run")
    print(f"  GPU left running by mistake: ${G5_HOURLY * 24:.2f} a day (g5), ${G6_HOURLY * 24:.2f} a day (g6)")
    print(f"  GPU 4 hours a week: ${4 * G5_HOURLY * 52 / 12:.0f} a month (g5)")

    scenario("B. One hospital", 3_000, 2)
    scenario("C. 50 hospitals, minimum", 150_000, 2)
    scenario("C. 50 hospitals, peak capacity", 150_000, 4)


if __name__ == "__main__":
    main()
