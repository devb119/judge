# Data

## Case samples

`case_samples/example.json` and the dossiers in `case_samples/scenarios/` are invented for testing. They cover a straightforward case, contradictory witnesses, a possible statutory exception, legislation outside the corpus, and missing evidence. Courtroom workflow outputs default to `runs/`, which Git ignores. Keep private case material out of this directory.

## Official Queensland legislation

Use the whole-Act QuILLS XML export from the Queensland Legislation website. Its nested elements, version descriptor, validity dates and native IDs support deterministic extraction. The site also publishes HTML and PDF and operates a separately registered API. The parser uses public XML exports and can accept files saved manually through the official XML download. Requests stop when the site refuses access. [Official format and download guidance](https://www.legislation.qld.gov.au/help/legislation) · [API access agreement](https://www.legislation.qld.gov.au/api/usage-guidelines)

The originals are © The State of Queensland. Queensland Legislation generally licenses site material under CC BY 4.0 unless otherwise stated. Retain the original copyright notice, check for source-specific exceptions, attribute the State of Queensland and the Queensland Legislation website, and use the prescribed wording for changed material with the full download date. The API includes the attribution for parsed material. [Queensland Legislation copyright and attribution](https://www.legislation.qld.gov.au/copyright) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## Storage and source selection

- The packaged [source manifest](../backend/judge_api/legislation/sources.toml) lists Criminal Code Act 1899, Evidence Act 1977, and Justices Act 1886. Configure a TOML manifest with `JUDGE_LEGISLATION_SOURCES_FILE`. To add an Act such as Penalties and Sentences Act 1992, Acts Interpretation Act 1954, or Jury Act 1995, verify its official ID, exact title, XML structure, and minimum expected section count before adding it to the manifest. The fetcher uses the same allowlisted whole-Act URL pattern for every configured Act.
- The default archive lives under `data/legislation/`, which Git ignores. `JUDGE_LEGISLATION_STORAGE` overrides it. Original XML is kept under SHA-256-based paths. The database stores relative archive references. In Compose the host `data/` directory is mounted at `/workspace/data`. Use a path available inside the container when overriding an archive or registry path.
- Keep downloaded corpora, private material, credentials, and generated indexes out of Git. Back up the archive and database together. A failed database transaction can leave an unreferenced archive file. An interrupted CLI process can leave an ingestion attempt marked `running` without publishing a partial version.

## Phase 3 verification

The four versions below were downloaded directly from the official site on 27 December 2026 and published to a temporary PostgreSQL 17.12 database. Re-importing the three current files from disk reported `unchanged`. The validity end date was absent from all four XML files and remains null, including for the historical Evidence reprint.

| Act and official XML | Valid from | Official version ID | Sections (present) | Other rows | Total |
| --- | --- | --- | ---: | ---: | ---: |
| [Criminal Code Act 1899](https://www.legislation.qld.gov.au/view/whole/xml/inforce/current/act-1899-009) | 2026-12-14 | `a98747e7-9ca9-487b-b836-ede294a3d933` | 1,140 (823) | 5,748 | 6,888 |
| [Evidence Act 1977](https://www.legislation.qld.gov.au/view/whole/xml/inforce/current/act-1977-047) | 2026-10-29 | `7813bcb5-046e-4e8a-80cd-a1bfd3405a17` | 497 (492) | 3,514 | 4,011 |
| [Justices Act 1886](https://www.legislation.qld.gov.au/view/whole/xml/inforce/current/act-1886-017) | 2025-09-20 | `1be91280-376b-4115-bb31-79d50b368e3b` | 392 (247) | 1,517 | 1,909 |
| [Evidence Act 1977 at 15 August 2026](https://www.legislation.qld.gov.au/view/whole/xml/inforce/2026-08-15/act-1977-047) | 2026-07-01 | `574fc985-0525-424e-bede-53a5ce32c53d` | 495 (490) | 3,496 | 3,991 |

All four passed Act and version identity, original and parsed SHA-256, hierarchy, ordering, and provision validation. Spot checks against the XML and paginated API covered the Criminal Code Act's enclosing section 1 and Schedule 1 sections 1 and 245, Evidence Act section 43 and Schedule 3, and Justices Act sections 4 and 23A. The Criminal Code's enclosing and scheduled section 1 records have different paths and anchors. [Criminal Code reprint](https://www.legislation.qld.gov.au/view/whole/html/inforce/2026-12-14/act-1899-009) · [Evidence Act reprint](https://www.legislation.qld.gov.au/view/whole/html/inforce/2026-10-29/act-1977-047) · [Justices Act reprint](https://www.legislation.qld.gov.au/view/whole/html/inforce/2025-09-20/act-1886-017)

The first trial rejected unsupported QuILLS wrappers before publication. The final runs retained warnings for 38 unresolved internal targets in the Criminal Code, 9 in each Evidence reprint, and 1 in Justices. An unresolved target can point to an inline anchor, a repealed reference, or material outside the extracted hierarchy. The parser keeps the reference and its label for review. One Criminal Code table was linearised as text, with its layout available in the original XML. Inline definitions remain in their enclosing provision, while structured definition elements also have their own rows. The parser handles the verified QuILLS vocabulary and reports unsupported operative markup. PDF-only and HTML editions are outside the supported parser coverage.
