/** @odoo-module */

import {registry} from "@web/core/registry";
import {clickOnSave} from "@website/js/tours/tour_utils";

// From the builder of the published page, the floating "Save as version"
// button freezes the current content as a new draft version.
//
// Note: the tour does not wait on internal builder classes (e.g.
// .o_builder_sidebar_open); the module's own button only appears once the
// builder is in edit mode, so it anchors the tour to this module.
function steps() {
    const tourSteps = [
        {
            content: "The builder entered edit mode and the button is shown",
            trigger: ".o_website_page_versioning_save_as_version",
            timeout: 30000,
        },
        {
            content: "Click on the Save as version button",
            trigger: ".o_website_page_versioning_save_as_version",
            run: "click",
        },
        {
            content: "A version is created",
            trigger: ".o_notification:contains('Version created')",
            timeout: 20000,
            run: () => undefined,
        },
        ...clickOnSave(),
        {
            content: "The Save as version button is removed after leaving the builder",
            trigger: "body:not(:has(.o_website_page_versioning_save_as_version))",
            run: () => undefined,
        },
    ];
    // clickOnSave() adds the internal noPrepend marker; the tour schema
    // rejects it when the tour is registered directly.
    return tourSteps.map((step) => {
        delete step.noPrepend;
        return step;
    });
}

registry.category("web_tour.tours").add("wpv_save_as_version", {
    test: true,
    steps,
});
