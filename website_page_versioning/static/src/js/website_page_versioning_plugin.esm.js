/** @odoo-module */

// Odoo 19 builder plugin: draft editing, "Save as version" and draft banner.

import {mountComponent} from "@web/env";
import {Plugin} from "@html_editor/plugin";
import {registry} from "@web/core/registry";
import {_t} from "@web/core/l10n/translation";
import {DraftBanner} from "./draft_banner.esm.js";

export class WebsitePageVersioningPlugin extends Plugin {
    static id = "websitePageVersioning";
    static dependencies = ["savePlugin", "history", "dom"];
    static shared = [];

    resources = {};

    setup() {
        this.orm = this.services.orm;
        this.notification = this.services.notification;
        this.user = this.services.user;
        this.draftVersionId = this.getEditedVersionId();
        this.dirty = false;
        this.bindDirtyTracking();
        if (this.draftVersionId) {
            this.hidePreviewRibbon();
            this.showDraftBanner();
        } else {
            this.bindSaveAsVersionButton();
        }
    }

    /**
     * The "Save as version" button only appears while the builder is actually
     * editing the page (the user clicked "Edit" in the builder top bar). Odoo
     * 19 reflects that state with the "o_builder_open" class on the body, so
     * the button follows that class: shown when editing, removed when leaving
     * edit mode.
     */
    bindSaveAsVersionButton() {
        const isEditing = () =>
            window.document.body.classList.contains("o_builder_open");
        const sync = () => {
            if (isEditing() && this.isSupportedBuilderPage()) {
                this.showSaveAsVersionButton();
            } else {
                this.hideSaveAsVersionButton();
            }
        };
        sync();
        this.editObserver = new MutationObserver(sync);
        this.editObserver.observe(window.document.body, {
            attributes: true,
            attributeFilter: ["class"],
        });
    }

    /**
     * Return whether the current builder page supports the "Save as version"
     * action. Modules with other version targets can exclude their pages.
     */
    isSupportedBuilderPage() {
        return true;
    }

    hideSaveAsVersionButton() {
        const btn = window.document.querySelector(
            ".o_website_page_versioning_save_as_version"
        );
        if (btn) {
            btn.remove();
        }
    }

    /**
     * Track whether the editable content has unsaved changes so switching
     * versions or opening the published page cannot discard work silently.
     */
    bindDirtyTracking() {
        const editable = this.editable;
        if (editable) {
            editable.addEventListener("input", this.markDirty, {capture: true});
        }
    }

    markDirty = () => {
        this.dirty = true;
    };

    clearDirty = () => {
        this.dirty = false;
    };

    confirmDiscard() {
        if (!this.dirty) {
            return true;
        }
        return window.confirm(
            _t("You have unsaved changes in this draft. Discard them and continue?")
        );
    }

    /**
     * Show a floating "Save as version" button when editing the published
     * page, so the current content can be frozen as a new draft version.
     */
    showSaveAsVersionButton() {
        if (
            window.document.querySelector(".o_website_page_versioning_save_as_version")
        ) {
            return;
        }
        const button = window.document.createElement("button");
        button.type = "button";
        button.className = "o_website_page_versioning_save_as_version";
        const icon = window.document.createElement("i");
        icon.className = "fa fa-camera";
        icon.setAttribute("role", "img");
        const text = window.document.createElement("span");
        text.textContent = _t("Save as version");
        button.append(icon, text);
        button.addEventListener("click", () => this.saveAsVersion());
        window.document.body.appendChild(button);
    }

    /**
     * Capture the current page content as a new draft version.
     */
    async saveAsVersion() {
        const viewIds = [
            ...new Set(
                Array.from(
                    this.document?.querySelectorAll(
                        "[data-oe-model='ir.ui.view'][data-oe-id]"
                    ) || []
                ).map((el) => parseInt(el.dataset.oeId, 10))
            ),
        ].filter((id) => !Number.isNaN(id));
        if (!viewIds.length) {
            this.notification.add(_t("Could not identify the page."), {
                type: "danger",
            });
            return;
        }
        try {
            await this.orm.call("website.page.version", "capture_from_views", [
                viewIds,
            ]);
            this.notification.add(_t("Version created."), {type: "success"});
        } catch {
            this.notification.add(_t("Failed to create version."), {
                type: "danger",
            });
        }
    }

    /**
     * Hide the frontend preview ribbon when editing inside the builder,
     * because the builder banner already shows the same information.
     */
    hidePreviewRibbon() {
        const ribbon = this.document?.querySelector(
            ".o_website_page_versioning_preview_ribbon"
        );
        if (ribbon) {
            ribbon.remove();
        }
    }

    /**
     * Remove the draft banner when the builder is closed.
     */
    destroy() {
        if (this.editObserver) {
            this.editObserver.disconnect();
            this.editObserver = null;
        }
        this.hideSaveAsVersionButton();
        const editable = this.editable;
        if (editable) {
            editable.removeEventListener("input", this.markDirty, {capture: true});
        }
        if (this.bannerApp) {
            this.bannerApp.destroy();
            this.bannerApp = null;
        }
        if (this.bannerRoot) {
            this.bannerRoot.remove();
            this.bannerRoot = null;
        }
        super.destroy();
    }

    /**
     * Navigate the builder to another version of the same page.
     * @param {Number} versionId
     */
    switchVersion(versionId) {
        if (!versionId || versionId === this.draftVersionId) {
            return;
        }
        if (!this.confirmDiscard()) {
            return;
        }
        const url = new URL(this.document.location.href);
        url.searchParams.set("wpv_version_id", versionId);
        const builderUrl = `/odoo/action-website.website_preview?path=${encodeURIComponent(
            url.pathname + url.search
        )}&enable_editor=1`;
        window.location.href = builderUrl;
    }

    /**
     * Open the published page (without the version parameter) in a new tab.
     */
    openPublished() {
        if (!this.confirmDiscard()) {
            return;
        }
        const url = new URL(this.document.location.href);
        url.searchParams.delete("wpv_version_id");
        window.open(url.href, "_blank");
    }

    /**
     * Save the editor changes (if any) and activate the version being edited.
     */
    async publishVersion() {
        if (!this.draftVersionId) {
            return;
        }
        try {
            const savePlugin = this.dependencies?.savePlugin;
            if (savePlugin && typeof savePlugin.save === "function") {
                await savePlugin.save();
            }
            await this.orm.call("website.page.version", "action_activate", [
                this.draftVersionId,
            ]);
            this.clearDirty();
            this.notification.add(_t("Version activated."), {
                type: "success",
            });
            window.setTimeout(() => window.location.reload(), 800);
        } catch {
            this.notification.add(_t("Failed to activate version."), {
                type: "danger",
            });
        }
    }

    /**
     * Return the version id currently being edited, if any.
     * @returns {number|null}
     */
    getEditedVersionId() {
        const doc = this.document;
        if (!doc || !doc.location) {
            return null;
        }
        const params = new URLSearchParams(doc.location.search);
        const raw = params.get("wpv_version_id");
        if (!raw) {
            return null;
        }
        const id = parseInt(raw, 10);
        return Number.isNaN(id) ? null : id;
    }

    /**
     * Show a panel in the builder to manage draft versions and the
     * published page.
     */
    async showDraftBanner() {
        if (this.bannerRoot) {
            return;
        }
        const target = window.document.createElement("div");
        window.document.body.appendChild(target);
        this.bannerRoot = target;
        const env = odoo.__WOWL_DEBUG__?.root?.env;
        let hasDevAccess = false;
        if (this.user?.hasGroup) {
            hasDevAccess = Boolean(await this.user.hasGroup("base.group_no_one"));
        }
        try {
            this.bannerApp = await mountComponent(DraftBanner, target, {
                env,
                props: {
                    versionId: this.draftVersionId,
                    orm: this.orm,
                    hasDevAccess,
                    onPublish: () => this.publishVersion(),
                    onSwitchVersion: (versionId) => this.switchVersion(versionId),
                    onOpenPublished: () => this.openPublished(),
                },
            });
        } catch (error) {
            console.error("Failed to mount the versioning banner:", error);
        }
    }
}

registry
    .category("website-plugins")
    .add(WebsitePageVersioningPlugin.id, WebsitePageVersioningPlugin);
