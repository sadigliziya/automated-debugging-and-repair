"""Data models for template-based repair (Assignment 3).

Small, JSON-serialisable dataclasses shared between the template repairer, the
validator, the ranker and the repair runner. Like the Assignment 1/2 models
they are dependency-free so they drop straight into the run-artifact machinery.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CandidatePatch:
    """One candidate patch produced by a fix template.

    Attributes:
        candidate_id: 1-based generation index (generation order).
        template: Name of the template that produced it.
        file: File the patch targets.
        line: 1-based line the template edited.
        diff: The patch as a unified diff.
        removed: Stripped source lines the patch removes.
        added: Stripped source lines the patch adds.
    """

    candidate_id: int
    template: str
    file: str
    line: int
    diff: str
    removed: List[str] = field(default_factory=list)
    added: List[str] = field(default_factory=list)

    @property
    def changed_lines(self) -> int:
        """Patch size: number of added + removed lines."""
        return len(self.removed) + len(self.added)

    @property
    def edit_distance(self) -> int:
        """Character-level size of the edit (the finer simplicity metric).

        Line counting cannot separate single-line template edits -- every one of
        them removes one line and adds one, so all candidates tie at 2 and any
        ranking over them degenerates to generation order. Comparing the removed
        and added text character-by-character does discriminate: a two-character
        anchor swap scores far below a twenty-character keyword insertion.
        """
        import difflib

        before, after = "\n".join(self.removed), "\n".join(self.added)
        matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
        changed = 0
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "equal":
                changed += (i2 - i1) + (j2 - j1)
        return changed

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["changed_lines"] = self.changed_lines
        data["edit_distance"] = self.edit_distance
        return data


@dataclass
class PatchEvaluation:
    """A candidate patch plus its validation verdict."""

    candidate: CandidatePatch
    plausible: bool
    correct: bool
    tests_passed: int
    tests_total: int
    fl_score: float = 0.0
    error: str = ""
    generation_rank: int = 0
    ranked_rank: Optional[int] = None
    validation: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "plausible": self.plausible,
            "correct": self.correct,
            "tests_passed": self.tests_passed,
            "tests_total": self.tests_total,
            "fl_score": round(self.fl_score, 6),
            "error": self.error,
            "generation_rank": self.generation_rank,
            "ranked_rank": self.ranked_rank,
            "validation": self.validation,
        }


@dataclass
class RepairReport:
    """Full outcome of repairing one bug under one FL mode.

    This is what the template repairer stashes in ``RepairResult.details`` and
    what the repair runner writes into ``results.json``.
    """

    project: str
    bug_id: int
    fl_mode: str
    fl_technique: str
    templates_enabled: List[str]
    ranker: str
    budget: int
    candidates_total: int
    plausible_count: int
    correct_count: int
    time_to_first_plausible: Optional[float]
    total_time_seconds: float
    first_correct_rank_generation: Optional[int]
    first_correct_rank_ranked: Optional[int]
    #: Same comparison over the whole candidate set rather than the plausible
    #: subset. On bugs where only one patch is plausible the plausible-only
    #: ranks are both 1 and say nothing; these show what the ranker actually did.
    first_correct_candidate_rank_generation: Optional[int] = None
    first_correct_candidate_rank_ranked: Optional[int] = None
    #: Ground-truth location in the real project file, for reference. Candidate
    #: line numbers are relative to the reproduction, not the real file.
    ground_truth_location: Optional[Dict[str, Any]] = None
    suspicious_lines: List[Dict[str, Any]] = field(default_factory=list)
    patches: List[PatchEvaluation] = field(default_factory=list)
    execution_mode: str = "simulated"
    localization_provenance: Dict[str, Any] = field(default_factory=dict)
    developer_patch_source: str = "catalog-scenario"
    modified_files: List[str] = field(default_factory=list)
    ranking_improved: Optional[bool] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project": self.project,
            "bug_id": self.bug_id,
            "fl_mode": self.fl_mode,
            "fl_technique": self.fl_technique,
            "templates_enabled": self.templates_enabled,
            "ranker": self.ranker,
            "budget": self.budget,
            "candidates_total": self.candidates_total,
            "plausible_count": self.plausible_count,
            "correct_count": self.correct_count,
            "time_to_first_plausible": (
                round(self.time_to_first_plausible, 6)
                if self.time_to_first_plausible is not None
                else None
            ),
            "total_time_seconds": round(self.total_time_seconds, 6),
            "first_correct_rank_generation": self.first_correct_rank_generation,
            "first_correct_rank_ranked": self.first_correct_rank_ranked,
            "first_correct_candidate_rank_generation": (
                self.first_correct_candidate_rank_generation
            ),
            "first_correct_candidate_rank_ranked": (
                self.first_correct_candidate_rank_ranked
            ),
            "ground_truth_location": self.ground_truth_location,
            "suspicious_lines": self.suspicious_lines,
            "patches": [p.to_dict() for p in self.patches],
            "execution_mode": self.execution_mode,
            "localization_provenance": self.localization_provenance,
            "developer_patch_source": self.developer_patch_source,
            "modified_files": self.modified_files,
            "ranking_improved": self.ranking_improved,
        }
