Odoo keeps accents and other non-ASCII characters in the URLs of the website.
Once copied or shared, such URLs are often displayed percent-encoded and become
unreadable (e.g. `/shop/v%C3%A9lo-%C3%A9lectrique-1`).

This module transliterates them to ASCII:

| Name            | Odoo              | With this module  |
| --------------- | ----------------- | ----------------- |
| Vélo électrique | `vélo-électrique` | `velo-electrique` |
| Cœur            | `cœur`            | `coeur`           |
| Größe           | `größe`           | `grosse`          |

It applies to the URLs of records (products, categories, blog posts...) and of
website pages.

Non-Latin scripts are transliterated too, e.g. `你好` becomes `ni-hao`. This
module is not suited for websites that need URLs in such scripts.
