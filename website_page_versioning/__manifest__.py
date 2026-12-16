# Copyright 2025 Domatix
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Website Page Versioning",
    "summary": "Version and schedule website page content on the same URL",
    "version": "19.0.1.0.0",
    "category": "Website",
    "author": "Domatix, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/website",
    "license": "AGPL-3",
    "depends": ["website"],
    "data": [
        "security/website_page_versioning_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "wizard/website_page_version_wizard_views.xml",
        "views/website_page_views.xml",
        "views/website_page_versioning_templates.xml",
        "views/compare_templates.xml",
        "views/website_page_version_views.xml",
        "views/website_page_schedule_views.xml",
        "views/website_page_versioning_menus.xml",
    ],
    "demo": [
        "demo/demo_data.xml",
    ],
    "assets": {
        "website.website_builder_assets": [
            "website_page_versioning/static/src/scss/website_page_versioning_builder.scss",
            "website_page_versioning/static/src/js/draft_banner.esm.js",
            "website_page_versioning/static/src/xml/draft_banner.xml",
            "website_page_versioning/static/src/js/website_page_versioning_plugin.esm.js",
        ],
        "web.assets_frontend": [
            "website_page_versioning/static/src/scss/website_page_versioning.scss",
            "website_page_versioning/static/src/js/compare_page.esm.js",
        ],
        "web.assets_tests": [
            "website_page_versioning/static/tests/tours/*.js",
        ],
        "web.assets_unit_tests_setup": [
            "website_page_versioning/static/src/js/draft_banner.esm.js",
        ],
        "web.assets_unit_tests": [
            "website_page_versioning/static/src/xml/draft_banner.xml",
            "website_page_versioning/static/tests/*.test.js",
        ],
    },
    "development_status": "Beta",
}
