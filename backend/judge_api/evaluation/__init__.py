"""Scientific evaluation of JUDGE (Phase 9).

The package keeps six concerns apart:

- ``datasets``: versioned benchmark inputs, kept separate from annotations.
- ``scheduler``: experiments executed as ordinary persisted workflow runs.
- ``metrics`` and ``scoring``: deterministic automatic evaluation.
- ``annotation``: human expert review records and agreement.
- ``analysis``: paired statistics over case-level observations.
- ``exports`` and ``api``: presentation and publication artefacts.

Nothing here runs a second courtroom engine. Every observation refers to a
genuine workflow run created through the existing run queue, or to an
explicitly labelled offline test execution.
"""

EVALUATION_VERSION = "evaluation-1.0"
