# ADR-MDR-002: Persistent Business Process occurrences

**Status:** Implemented locally, pending owner review. **Version:** 1.1.0.

The upstream MDR service owns process extraction, documentary evidence and source-local relationships. Each occurrence receives a persistent registry ID scoped to its document and extraction context. Repeated labels in separate documents remain separate; repeated evidence within an unambiguous context is merged. Ambiguous identity replacement receives a new ID. The revision digest is separate from the collection label and corpus snapshot.

The extractor combines explicit process headings, named definitions, overview diagrams, stereotyped use cases and labelled fields. It retains raw names, evidence lines, field status, scope, group/activity candidates and diagram arrows. It does not infer Ecore correspondence or convert association into temporal order. CAPE group headings remain ambiguous. A separate offline validator pins PlantUML version and SANDBOX policy; its results are imported only when every diagram ID and revision matches the same snapshot. Consumer tools stay read-only.

Release dates use trusted source metadata or labelled filename candidates. A documented business-area table is the only current source for domain assignment; unknown is explicit. Original image bytes are unavailable until a verified conversion manifest links each image to a diagram. Proxy integration must forward these statuses without silently promoting candidates or substituting stale identities.
