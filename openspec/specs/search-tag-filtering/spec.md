# search-tag-filtering Specification

## Purpose
How the search `--tag` filter resolves a tag value: it matches whether the tag lives in entity frontmatter (`entity.tags_json`) or inline on an observation (`observation.tags`), identically on the SQLite and Postgres backends.

## Requirements
### Requirement: `--tag` matches tags at either level

The search `--tag <value>` filter SHALL match a tag whether it lives in entity frontmatter (`entity.tags_json`) or inline on an observation (`observation.tags`). An entity SHALL be returned by a `--tag` query if the tag value is present at either level. This SHALL hold on both the SQLite and the Postgres search backends.

#### Scenario: Inline-only observation tag is found
- **WHEN** a note has no `slippage` tag in its frontmatter `tags:`
- **AND** one of its observations carries the inline tag `#slippage` (stored in `observation.tags`)
- **AND** `bm tool search-notes --tag slippage` is run
- **THEN** the note is returned

#### Scenario: Entity-frontmatter tag still matches (no regression)
- **WHEN** a note has `tags: [python]` in its frontmatter and no observation tags
- **AND** `bm tool search-notes --tag python` is run
- **THEN** the note is returned (existing behavior preserved)

#### Scenario: Tag absent at both levels is not matched
- **WHEN** a note has neither a frontmatter tag nor an observation tag equal to `missing`
- **AND** `bm tool search-notes --tag missing` is run
- **THEN** the note is not returned

### Requirement: Both search backends resolve tags identically

The SQLite and Postgres search repositories SHALL implement the observation-tag match with backend-appropriate JSON syntax (SQLite `json_each`; Postgres JSON containment/operators), producing identical result sets for the same `--tag` query. A divergence between backends is a defect.

#### Scenario: SQLite and Postgres agree on an inline tag
- **WHEN** the same note (frontmatter tag absent, observation tag `#slippage` present) is queried with `--tag slippage`
- **THEN** it is returned by both the SQLite and the Postgres search repository

### Requirement: `--tag` help text is tag-level-agnostic

The `--tag` option's help text SHALL NOT imply frontmatter-only matching. It SHALL describe `--tag` as filtering by tag regardless of whether the tag is an entity frontmatter tag or an observation inline tag.

#### Scenario: Help text no longer says frontmatter-only
- **WHEN** `bm tool search-notes --help` is run
- **THEN** the `--tag` option description does not claim "frontmatter tag" exclusivity and indicates tags at either level are matched

### Requirement: No new flag required on the fork to span levels

On the fork, spanning both tag levels SHALL require no additional flag — `--tag` alone SHALL span entity and observation tags. The `--tag-include-observations` explicit-separation variant is an upstream-friendly option that is documented but NOT implemented on the fork.

#### Scenario: `--tag` alone spans both levels
- **WHEN** `bm tool search-notes --tag slippage` is run with no other tag-related flag
- **THEN** both entity-frontmatter and observation inline `slippage` tags are matched

