This module adds a content lifecycle to Odoo website pages, always on the same URL:

- **Page versioning**: capture frozen snapshots of any `website.page` (all languages,
  including embedded `oe_structure` blocks), edit drafts on the same URL without
  publishing them, and restore any previous version.
- **Campaign scheduling**: activate a version automatically during a configurable date
  range; at the end date the configured behavior is applied (restore the previous
  version or keep the activated one). Without an end date the version stays active until
  the campaign is cancelled.

The URL never changes, so there is no negative SEO impact. Versions are stored as frozen
data (not as duplicated views), so module updates never propagate into them.

Product page versioning is provided by the companion module
`website_sale_product_versioning`.
