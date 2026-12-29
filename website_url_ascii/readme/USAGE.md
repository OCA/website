Install the module: there is nothing to configure.

- **Records**: URLs change immediately. Visitors using the previous URL are
  redirected (301) to the new one. This does not apply to the records of model
  pages (`/model/<page>/<record>`): Odoo answers "not found" when the URL is not
  the current one, so add redirections if such URLs are already in use.
- **Website pages**: the URL is stored on the page. Existing pages keep their
  URL until it is modified. Enable the redirection from the old URL when
  changing it in the page properties.
- **Sitemap**: it lists the new URLs. Odoo caches it, so it can take up to 12
  hours to be updated.
