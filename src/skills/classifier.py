"""Skill Classification System - determines expertise domains for tasks."""

from __future__ import annotations

from src.config import get_config


SKILL_TAXONOMY = [
    "python", "javascript", "typescript", "go", "rust", "java",
    "kubernetes", "docker", "devops", "ci_cd",
    "networking", "security", "cloud_architecture",
    "database", "sql", "nosql", "caching",
    "machine_learning", "data_engineering", "analytics",
    "frontend", "backend", "api_design", "microservices",
    "testing", "debugging", "performance",
    "aws", "gcp", "azure",
]


class SkillClassifier:
    """3B model-based skill domain classifier."""

    def classify(self, task: str, hint_domains: list[str] | None = None) -> dict:
        # Phase 1: return hint domains from executive controller
        # Phase 2+: implement 3B model classification
        return {
            "primary_skill": hint_domains[0] if hint_domains else "general",
            "secondary_skills": hint_domains[1:] if hint_domains else [],
            "confidence": {},
            "unknown_domain": False,
        }


skill_classifier: SkillClassifier | None = None


def get_skill_classifier() -> SkillClassifier:
    global skill_classifier
    if skill_classifier is None:
        skill_classifier = SkillClassifier()
    return skill_classifier
