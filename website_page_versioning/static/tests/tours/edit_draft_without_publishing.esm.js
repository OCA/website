/** @odoo-module */

import {registry} from "@web/core/registry";
import {clickOnSave} from "@website/js/tours/tour_utils";

// Editing a draft version in the builder must update the snapshot without
// touching the published page. The test passes the builder URL with the
// version id via start_tour, so the tour is registered directly.
//
// Note: the tour does not wait on internal builder classes (e.g.
// .o_builder_sidebar_open); the draft banner is module-owned and only
// mounts once the builder loaded the draft preview, so it anchors the tour
// to this module. The save steps come from the core tour utils.
function steps() {
    const tourSteps = [
        {
            content: "The draft version banner is visible",
            trigger: ".o_website_page_versioning_draft_banner",
            timeout: 30000,
            run: () => undefined,
        },
        {
            content: "Click on a paragraph to edit it",
            trigger: ":iframe .s_text_block p",
            run: "click",
        },
        {
            content: "Replace the paragraph text",
            trigger: ":iframe .s_text_block p",
            run() {
                this.anchor.textContent = "WPV_TOUR_EDITED_TEXT";
                this.anchor.dispatchEvent(new InputEvent("input", {bubbles: true}));
            },
        },
        ...clickOnSave(),
    ];
    // ClickOnSave() adds the internal noPrepend marker; the tour schema
    // rejects it when the tour is registered directly.
    return tourSteps.map((step) => {
        delete step.noPrepend;
        return step;
    });
}

registry.category("web_tour.tours").add("wpv_edit_draft_without_publishing", {
    test: true,
    steps,
});
