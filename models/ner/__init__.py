"""Clinical Named Entity Recognition (NER) via Amazon Comprehend Medical."""

from models.ner.client import (
    ClinicalEntity,
    ClinicalNERClient,
    EntityAttribute,
    NERError,
    NERResult,
    verify_clinical_entities,
)

__all__ = [
    "ClinicalEntity",
    "ClinicalNERClient",
    "EntityAttribute",
    "NERError",
    "NERResult",
    "verify_clinical_entities",
]

