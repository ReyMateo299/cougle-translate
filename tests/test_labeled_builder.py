import json
import random

from evaluation.labeled.build_labeled_set import (
    dedupe_against, drug_names, jaccard, make_examples, parse_llm_examples, split_for,
)
from evaluation.labeled.inject import change_number, drop_clause, drop_negation, swap_drug

RNG = random.Random(1)


def test_change_number():
    assert change_number("Tome 5 mg cada 8 horas.", random.Random(0)) in {"Tome 50 mg cada 8 horas.", "Tome 5 mg cada 80 horas."}
    assert change_number("Tome 2,5 mg.", RNG) == "Tome 25 mg."
    assert change_number("Tome 500 mg.", RNG) == "Tome 50 mg."
    assert change_number("Descanse.", RNG) is None


def test_drop_negation_or_swap_action():
    assert drop_negation("No conduzca de noche.", RNG) == "Conduzca de noche."
    assert drop_negation("Tome la pastilla antes de comer.", RNG) == "Tome la pastilla después de comer."
    assert drop_negation("Descanse.", RNG) is None


def test_swap_drug():
    out = swap_drug("Tome Xgeva cada mes.", RNG, ["Xgeva", "Ultracet", "Anuva"])
    assert out in {"Tome Ultracet cada mes.", "Tome Anuva cada mes."}
    assert swap_drug("Descanse.", RNG, ["Xgeva"]) is None


def test_drop_clause():
    assert drop_clause("Descanse dos días, y llame a su médico.", RNG) == "Descanse dos días."
    assert drop_clause("Descanse.", RNG) is None


def test_split_is_deterministic_and_groups_by_source():
    assert split_for("Take 5 mg.", 0.3) == split_for("take 5 MG. ", 0.3)
    assert {split_for(f"sentence {i}", 0.3) for i in range(50)} == {"dev", "test"}


def test_jaccard_and_drug_names():
    assert jaccard("do not drive", "Do not drive.") == 1.0
    assert jaccard("a b", "c d") == 0.0
    rows = ["Anuva 50 tablet should be taken once.", "Xgeva injection 120 mg should be taken.", "Rest well."]
    assert set(drug_names(rows)) >= {"Anuva", "Xgeva"}


def test_make_examples_labels_and_keeps_copies_in_one_split():
    pairs = [{"origin": "notes", "source": "Do not take 5 mg of Anuva, and rest.",
              "translation": "No tome 5 mg de Anuva, y descanse.", "split": None}]
    rows = make_examples(pairs, ["Anuva", "Xgeva"], random.Random(0), 0.3)
    kinds = {r["error_type"] for r in rows}
    assert kinds == {None, "dose_number", "negation_action", "drug_name", "omission"}
    assert len({r["split"] for r in rows}) == 1
    assert all(r["injected_by"] == ("rule" if r["has_error"] else None) for r in rows)
    forced = make_examples([{**pairs[0], "split": "test"}], ["Anuva", "Xgeva"], random.Random(0), 0.3)
    assert {r["split"] for r in forced} == {"test"}


def test_parse_llm_examples_validates():
    originals = {"x-1": {"source": "Take it after meals.", "translation": "Tómelo después de comer.", "split": "dev",
                         "origin": "notes"}}
    text = json.dumps({"examples": [
        {"id": "x-1", "error_type": "negation_action", "translation": "Tómelo antes de comer."},
        {"id": "x-1", "error_type": "dose_number", "translation": "Tómelo después de comer."},
        {"id": "nope", "error_type": "omission", "translation": "x"},
        {"id": "x-1", "error_type": "weird", "translation": "y"},
    ]})
    rows = parse_llm_examples(text, originals)
    assert len(rows) == 1
    assert rows[0]["injected_by"] == "llm" and rows[0]["split"] == "dev" and rows[0]["has_error"] is True


def test_parse_llm_examples_accepts_json_code_fence():
    originals = {"x-1": {"source": "Take it after meals.", "translation": "Tómelo después de comer.", "split": "test",
                         "origin": "notes"}}
    reply = "```json\n" + json.dumps({"examples": [
        {"id": "x-1", "error_type": "negation_action", "translation": "Tómelo antes de comer."}]},
        ensure_ascii=False) + "\n```"
    rows = parse_llm_examples(reply, originals)
    assert [r["id"] for r in rows] == ["x-1-llm-negation_action"]


def test_injection_prompt_is_model_neutral_and_explicit():
    from evaluation.labeled.build_labeled_set import INJECTION_SYSTEM

    low = INJECTION_SYSTEM.lower()
    assert "claude" not in low
    assert "must stay in spanish" in low and "exactly one" in low and "only json" in low


def test_swap_drug_is_case_sensitive_for_extracted_names():
    assert swap_drug("del que le han dicho", random.Random(0), ["Dicho", "Xgeva"]) is None
    assert swap_drug("Tome Warfarina o WARFARINA", random.Random(0), ["warfarina", "insulina"]) is not None


def test_drug_names_strips_trailing_english_words_and_spanish_collisions():
    names = drug_names(["Nemocade Take 1 tablet daily", "Dicho 5 tablet"])
    assert "Nemocade Take" not in names and "Nemocade" in names
    assert "Dicho" not in names


def test_drop_negation_ignores_non_instruction_negations():
    for text in ["Puede tomarse con o sin comida.", "No obstante, descanse.", "estudios no-clínicos"]:
        assert drop_negation(text, random.Random(0)) is None
    out = drop_negation("Sin embargo, tome la dosis.", random.Random(0))
    assert out is None or not out.startswith("Embargo")


def test_change_number_skips_non_doses():
    for text in ["(ver sección 4.4)", "en 1999", "el CYP P450", "Ver apartado 5", "aditivo E171 aquí"]:
        assert change_number(text, random.Random(0)) is None
    out = change_number("Tome 5 mg cada 8 horas.", random.Random(0))
    assert out in {"Tome 50 mg cada 8 horas.", "Tome 5 mg cada 80 horas."}
    assert change_number("Vea la sección 4.4. Tome 2 comprimidos.", random.Random(0)) == \
        "Vea la sección 4.4. Tome 20 comprimidos."


def test_drop_clause_rejects_tiny_or_dangling_fragments():
    assert drop_clause("Tome ahora, y luego continúe con la dosis habitual durante varias semanas más.", RNG) is None
    assert drop_clause("Tome la dosis o, y luego descanse en casa hoy.", RNG) is None


def test_dedupe_against_forces_near_duplicates_into_test():
    pairs = [{"origin": "emea", "source": "Do not take more than 5 mg daily.", "translation": "x", "split": None},
             {"origin": "emea", "source": "Rest well at home.", "translation": "y", "split": None}]
    out = dedupe_against(pairs, ["Do not take more than 5 mg daily"])
    assert [p["split"] for p in out] == ["test", None]


def test_drop_clause_keeps_short_clinical_omissions_but_not_lead_ins():
    assert drop_clause("No tome alcohol, y llame a su médico si tiene fiebre.", RNG) == "No tome alcohol."
    assert drop_clause("Por lo general, y además tome una dosis al día con agua durante todo el tratamiento "
                       "completo en casa.", RNG) is None


def test_change_number_units_ranges_and_no_percent():
    assert change_number("el 50% de los pacientes", random.Random(0)) is None
    assert change_number("dosis de 250 microgramos", random.Random(0)) == "dosis de 25 microgramos"
    assert change_number("2 mg/24 h", random.Random(0)) in {"20 mg/24 h", "2 mg/240 h"}
    assert change_number("125 y 250 mg", random.Random(0)) in {"1250 y 250 mg", "125 y 25 mg", "12 y 250 mg"}
    assert change_number("durante 6 meses", random.Random(0)) == "durante 60 meses"


def test_change_number_no_leading_zero():
    assert change_number("contiene 0,7 ml", random.Random(0)) == "contiene 7 ml"


def test_drop_negation_sin_becomes_con():
    assert drop_negation("Tómelo sin comida.", random.Random(0)) == "Tómelo con comida."
    assert drop_negation("Sin agua no lo tome.", random.Random(1)) in {"Con agua no lo tome.", "Sin agua lo tome."}
