/** @odoo-module */

import {queryOne} from "@odoo/hoot-dom";
import {beforeEach, describe, expect, test} from "@odoo/hoot";
import {allowTranslations, mountWithCleanup} from "@web/../tests/web_test_helpers";
import {DraftBanner} from "@website_page_versioning/js/draft_banner.esm";

describe.current.tags("website_page_versioning");

beforeEach(() => allowTranslations());

function mockOrm() {
    return {
        read: async () => [{id: 1, name: "Draft A", state: "draft", page_id: [10]}],
        searchRead: async () => [
            {id: 1, name: "Draft A", state: "draft"},
            {id: 2, name: "Published B", state: "published"},
        ],
    };
}

test("draft banner renders the version info and selector", async () => {
    let switched = null;
    await mountWithCleanup(DraftBanner, {
        env: {},
        noMainContainer: true,
        props: {
            versionId: 1,
            orm: mockOrm(),
            onPublish: () => undefined,
            onSwitchVersion: (id) => {
                switched = id;
            },
            onOpenPublished: () => undefined,
        },
    });
    expect(".o_website_page_versioning_draft_banner").toHaveCount(1);
    expect(
        queryOne(".o_website_page_versioning_version_select").selectedOptions[0]
            .textContent
    ).toBe("Draft A");
    expect(".o_website_page_versioning_badge").toHaveAttribute("data-state", "draft");
    expect(queryOne(".o_website_page_versioning_badge").textContent).toBe("Draft");
    expect(".o_website_page_versioning_version_select option").toHaveCount(2);
    expect(".o_website_page_versioning_publish_btn").toBeVisible();
    expect(".o_website_page_versioning_compare_link").toHaveAttribute(
        "href",
        "/wpv/compare/1"
    );
    const select = queryOne(".o_website_page_versioning_version_select");
    select.value = "2";
    select.dispatchEvent(new Event("change"));
    expect(switched).toBe(2);
});

test("published version hides the publish button", async () => {
    const orm = {
        read: async () => [
            {id: 2, name: "Published B", state: "published", page_id: [10]},
        ],
        searchRead: async () => [{id: 2, name: "Published B", state: "published"}],
    };
    await mountWithCleanup(DraftBanner, {
        env: {},
        noMainContainer: true,
        props: {
            versionId: 2,
            orm,
            onPublish: () => undefined,
            onSwitchVersion: () => undefined,
            onOpenPublished: () => undefined,
        },
    });
    expect(
        queryOne(".o_website_page_versioning_version_select").selectedOptions[0]
            .textContent
    ).toBe("Published B");
    expect(".o_website_page_versioning_publish_btn").not.toBeVisible();
    expect(".o_website_page_versioning_badge").toHaveAttribute(
        "data-state",
        "published"
    );
    expect(queryOne(".o_website_page_versioning_badge").textContent).toBe("Published");
});

test("archived versions cannot be selected for editing", async () => {
    let switched = null;
    const orm = mockOrm();
    orm.searchRead = async () => [
        {id: 1, name: "Draft A", state: "draft"},
        {id: 3, name: "Archived C", state: "archived"},
    ];
    await mountWithCleanup(DraftBanner, {
        env: {},
        noMainContainer: true,
        props: {
            versionId: 1,
            orm,
            onPublish: () => undefined,
            onSwitchVersion: (id) => {
                switched = id;
            },
            onOpenPublished: () => undefined,
        },
    });
    const select = queryOne(".o_website_page_versioning_version_select");
    expect(select.querySelector('option[value="3"]').disabled).toBe(true);
    select.value = "3";
    select.dispatchEvent(new Event("change"));
    expect(switched).toBe(null);
    expect(select.value).toBe("1");
});

test("an archived version shows its name and state", async () => {
    const orm = {
        read: async () => [
            {id: 3, name: "Archived C", state: "archived", page_id: [10]},
        ],
        searchRead: async () => [{id: 3, name: "Archived C", state: "archived"}],
    };
    await mountWithCleanup(DraftBanner, {
        env: {},
        noMainContainer: true,
        props: {
            versionId: 3,
            orm,
            onPublish: () => undefined,
            onSwitchVersion: () => undefined,
            onOpenPublished: () => undefined,
        },
    });
    expect(
        queryOne(".o_website_page_versioning_version_select").selectedOptions[0]
            .textContent
    ).toBe("Archived C");
    expect(".o_website_page_versioning_badge").toHaveAttribute(
        "data-state",
        "archived"
    );
    expect(".o_website_page_versioning_publish_btn").not.toBeVisible();
});
