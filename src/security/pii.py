"""PII Redaction - protects sensitive data before memory storage."""

from __future__ import annotations

from src.config import get_config


PII_PLACEHOLDERS = {
    "EMAIL": "[EMAIL]",
    "PERSON_NAME": "[NAME]",
    "IP_ADDRESS": "[IP_ADDRESS]",
    "CRYPTO_NUMBER": "[CREDENTIAL]",
    "PHONE_NUMBER": "[PHONE]",
    "DATE_OF_BIRTH": "[DOB]",
    "CREDIT_CARD": "[CREDIT_CARD]",
}


def redact_pii(text: str) -> str:
    """Scan and redact PII from text before storage."""
    config = get_config().section("security.pii")
    if not config.get("enabled", True):
        return text

    try:
        from presidio_analyzer import AnalyzerEngine
        from presidio_anonymizer import AnonymizerEngine
        analyzer = AnalyzerEngine()
        results = analyzer.analyze(text, language="en")
        if results:
            anonymizer = AnonymizerEngine()
            return anonymizer.anonymize(text, results)
    except Exception:
        pass
    return text
