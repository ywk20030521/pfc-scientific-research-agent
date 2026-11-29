"""统一枚举：状态、证据方向、结论等级与能力状态。

所有枚举均继承 str，便于 JSON 序列化与跨 Skill 交换。
禁止把 NOT_RUN / UNKNOWN / WARNING 自动转换为 PASS。
"""

from enum import Enum


class VerificationStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARNING = "WARNING"
    NOT_RUN = "NOT_RUN"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNKNOWN = "UNKNOWN"


NON_PASS_VERIFICATION_STATUSES = frozenset(
    {
        VerificationStatus.NOT_RUN,
        VerificationStatus.UNKNOWN,
        VerificationStatus.WARNING,
        VerificationStatus.NOT_APPLICABLE,
    }
)


class HypothesisStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    SUPPORTED = "SUPPORTED"
    REFUTED = "REFUTED"
    INCONCLUSIVE = "INCONCLUSIVE"
    SUPERSEDED = "SUPERSEDED"


class FindingStatus(str, Enum):
    OPEN = "OPEN"
    REVIEWED = "REVIEWED"
    ACTIONED = "ACTIONED"
    VERIFIED = "VERIFIED"
    REFUTED = "REFUTED"
    INCONCLUSIVE = "INCONCLUSIVE"
    SUPERSEDED = "SUPERSEDED"


FINDING_TRANSITIONS = {
    FindingStatus.OPEN: {
        FindingStatus.REVIEWED,
        FindingStatus.REFUTED,
        FindingStatus.INCONCLUSIVE,
        FindingStatus.SUPERSEDED,
    },
    FindingStatus.REVIEWED: {
        FindingStatus.ACTIONED,
        FindingStatus.REFUTED,
        FindingStatus.INCONCLUSIVE,
        FindingStatus.SUPERSEDED,
    },
    FindingStatus.ACTIONED: {
        FindingStatus.VERIFIED,
        FindingStatus.REFUTED,
        FindingStatus.INCONCLUSIVE,
        FindingStatus.SUPERSEDED,
    },
    FindingStatus.VERIFIED: {FindingStatus.SUPERSEDED, FindingStatus.REFUTED},
    FindingStatus.REFUTED: {FindingStatus.SUPERSEDED},
    FindingStatus.INCONCLUSIVE: {FindingStatus.REVIEWED, FindingStatus.SUPERSEDED},
    FindingStatus.SUPERSEDED: frozenset(),
}


class EvidenceDirection(str, Enum):
    SUPPORTS = "SUPPORTS"
    CONTRADICTS = "CONTRADICTS"
    CONTEXTUALIZES = "CONTEXTUALIZES"


class EvidenceSourceType(str, Enum):
    MODEL = "MODEL"
    RUN = "RUN"
    DATA = "DATA"
    ANALYSIS = "ANALYSIS"
    REFERENCE = "REFERENCE"
    VALIDATION = "VALIDATION"
    COUNTER = "COUNTER"


class ConfidenceLevel(str, Enum):
    E0 = "E0"
    E1 = "E1"
    E2 = "E2"
    E3 = "E3"
    E4 = "E4"


CONFIDENCE_DEFINITIONS = {
    ConfidenceLevel.E0: "No Evidence：尚无可用证据。",
    ConfidenceLevel.E1: "Exploratory：初步观察，尚未排除主要替代解释。",
    ConfidenceLevel.E2: "Supported within Scope：在明确范围内获得支持。",
    ConfidenceLevel.E3: "Independently Validated：独立数据、对照或重复试验支持。",
    ConfidenceLevel.E4: "Robust across Conditions：多工况与不确定性分析下稳健。",
}


class CapabilityStatus(str, Enum):
    IMPLEMENTED = "IMPLEMENTED"
    TESTED = "TESTED"
    REAL_ENV_VERIFIED = "REAL_ENV_VERIFIED"
    NOT_VERIFIED = "NOT_VERIFIED"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    DEPRECATED = "DEPRECATED"


class LifecycleStatus(str, Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    SUPERSEDED = "SUPERSEDED"
    ARCHIVED = "ARCHIVED"


class DatasetKind(str, Enum):
    RAW = "raw"
    NORMALIZED = "normalized"
    DERIVED = "derived"


class Dimension(str, Enum):
    D2 = "2D"
    D3 = "3D"


class DecisionAction(str, Enum):
    ACCEPT_CURRENT_RESULT = "ACCEPT_CURRENT_RESULT"
    ADD_CONTROL_EXPERIMENT = "ADD_CONTROL_EXPERIMENT"
    ADD_REPLICATES = "ADD_REPLICATES"
    EXPAND_PARAMETER_RANGE = "EXPAND_PARAMETER_RANGE"
    RUN_SENSITIVITY_STUDY = "RUN_SENSITIVITY_STUDY"
    REVISE_MODEL = "REVISE_MODEL"
    RECALIBRATE = "RECALIBRATE"
    IMPROVE_DATA_COLLECTION = "IMPROVE_DATA_COLLECTION"
    REVISE_HYPOTHESIS = "REVISE_HYPOTHESIS"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    STOP_WITH_LIMITATIONS = "STOP_WITH_LIMITATIONS"
